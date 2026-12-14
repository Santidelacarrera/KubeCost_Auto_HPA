'use strict';
const byId = id => document.getElementById(id);
let credential = '', tenant = '', base = '', view = 'overview', offset = 0, nextOffset = null, rows = [], requestGeneration = 0, sessionGeneration = 0;
// On the public static site (GitHub Pages) there is no engine at the page's origin: leave the field for the user.
byId('api').value = location.protocol.startsWith('http') && !location.hostname.endsWith('github.io') ? location.origin : '';
// Answers the engine computes from built-in example inputs (header X-KubeCost-Data-Source: sample, body data_source
// starting with "sample", or evidence_kind model_or_simulation) are remembered here so the UI can label them.
const sampleAnswers = new WeakSet();
function isSample(data){ return typeof data === 'object' && data !== null && sampleAnswers.has(data); }
function notice(message=''){byId('data-notice').textContent=message;byId('data-notice').hidden=!message;}
const titles = {alerts:'Alertas observadas',users:'Usuarios de la organización','predictions/backtests':'Evaluación temporal',overview:'Clústeres',rightsizing:'Recomendaciones',predictions:'Predicciones','consolidation/plans':'Planes de consolidación','finops/costs':'Costos importados','finops/reconciliations':'Conciliaciones','audit/decisions':'Auditoría',licenses:'Historial de licencias',plans:'Planes propuestos'};
function error(message=''){byId('error').textContent=message;byId('error').hidden=!message;}
async function api(path, payload){
  if(!credential) throw new Error('Conecta la API con una credencial.');
  const url=new URL(base+'/v1/'+path);url.searchParams.set('client_id',tenant);
  if(payload===undefined){url.searchParams.set('offset',offset);url.searchParams.set('limit',50);}
  let response;
  try{
    response=await fetch(url,{method:payload===undefined?'GET':'POST',headers:{Authorization:'Bearer '+credential,'Content-Type':'application/json'},body:payload===undefined?undefined:JSON.stringify({...payload,client_id:tenant}),signal:AbortSignal.timeout(15000)});
  }catch(e){
    if(e.name==='TimeoutError'||e.name==='AbortError') throw new Error('La API no respondió en 15 s.');
    throw new Error('No se pudo contactar la API ('+base+'). Revisa la dirección, CORS y el certificado TLS.');
  }
  const text=await response.text();
  let data;
  try{ data=text?JSON.parse(text):{}; }
  catch{ throw new Error(`${response.status}: la respuesta no es JSON. ¿La dirección apunta al motor de la API?`); }
  if(!response.ok) throw new Error(`${response.status}: ${(data&&data.error)||'La operación falló'}`);
  if(data && typeof data==='object' && (response.headers.get('X-KubeCost-Data-Source')==='sample'
      || String(data.data_source||'').startsWith('sample') || data.evidence_kind==='model_or_simulation')) sampleAnswers.add(data);
  return data;
}
function rowAction(button, path, payload){
  button.addEventListener('click', async () => {
    const generation = sessionGeneration;
    button.disabled = true;
    try{
      await api(path, payload);
      if(generation === sessionGeneration) await refresh();
    }catch(e){
      if(generation === sessionGeneration) error(e.message);
    }finally{
      button.disabled = false;
    }
  });
}
function render(){
  const container=byId('results');container.replaceChildren();
  const term=byId('filter').value.toLowerCase();
  const visible=rows.filter(row=>JSON.stringify(row).toLowerCase().includes(term));
  byId('empty').hidden=visible.length>0;byId('empty').textContent=rows.length?'Sin coincidencias en esta página.':'Sin datos registrados para esta sección.';
  renderCharts(visible);
  for(const row of visible){
    const item=document.createElement('details');item.className='record';
    const summary=document.createElement('summary');summary.textContent=[row.cluster_id||row.id||row.name||row.decision_id||row.invoice_id||row.provider||'Registro',row.workload,row.status,row.currency].filter(Boolean).join(' · ');
    const content=document.createElement('pre');content.textContent=JSON.stringify(row,null,2);
    item.append(summary,content);
    if(view==='users'){
      const edit=document.createElement('button');
      edit.textContent='Editar usuario';
      edit.addEventListener('click',()=>{
        byId('admin-action').value='users/update';
        adminRender();
        byId('admin-id').value=row.id;
        byId('admin-version').value=row.version;
        byId('admin-display_name').focus();
      });
      item.append(edit);
    }
    if(view==='predictions' && row.predicted_demand!=null && row.observed_demand==null){
      const observe=document.createElement('button');
      observe.textContent='Registrar demanda observada';
      observe.addEventListener('click',()=>{
        byId('operation').value='predictions/observe';
        operationRender();
        byId('operation-fields').querySelector('[name=id]').value=row.id;
        byId('operation-fields').querySelector('[name=timestamp]').focus();
      });
      item.append(observe);
    }
    if(view==='consolidation/plans' && row.status==='pending_approval'){
      const actions=document.createElement('div');actions.className='actions';
      for(const [label,decision] of [['Aprobar plan','approve'],['Rechazar','reject']]){
        const button=document.createElement('button');button.textContent=label;
        rowAction(button,'consolidation/decision',{id:row.id,version:row.version,decision});
        actions.append(button);
      }
      const note=document.createElement('p');note.textContent='Requiere un aprobador distinto. La aprobación no despacha cambios a Kubernetes.';item.append(note,actions);
    }
    if(view==='alerts' && row.status==='active'){
      const button=document.createElement('button');button.textContent='Reconocer alerta';
      rowAction(button,'alerts/ack',{id:row.id,version:row.ack_version});
      item.append(button);
    }
    container.append(item);
  }
}
async function refresh(){
  const generation=++requestGeneration;
  error();byId('loading').hidden=false;byId('refresh').disabled=true;
  rows=[];render();
  try{
    const data=await api(view==='overview'?'clusters':view);
    if(generation!==requestGeneration)return;
    rows=data.items||data.groups||data.decisions||(data.plans?Object.entries(data.plans).map(([name,limits])=>({name,...limits})):[]);
    nextOffset=data.next_offset??null;
    const notes=[];
    if(isSample(data)) notes.push('DATOS DE EJEMPLO: esta respuesta se calcula con entradas de ejemplo integradas; no es una medición de tu clúster ni una factura.');
    if(data.pricing_status==='proposal_no_live_charges') notes.push('Planes propuestos: precios indicativos, sin cobros reales.');
    if(view==='finops/costs') notes.push('Costos importados de tus exportaciones. Ningún ahorro está conciliado con una factura.');
    if(view==='alerts' && data.source) notes.push('Alertas calculadas a partir de latidos y recomendaciones recientes ('+data.source+').');
    notice(notes.join(' '));
    byId('view-title').textContent=titles[view];
    byId('page-label').textContent=rows.length ? `${offset+1}–${offset+rows.length} · ${data.total??rows.length} registros` : 'Sin resultados';
    byId('previous').disabled=offset===0;byId('next').disabled=nextOffset===null;
    if(view==='overview'){
      byId('cluster-count').textContent=data.total;
      byId('online-count').textContent=rows.filter(r=>r.status==='ONLINE').length+(data.next_offset!==null?' (página)':'');
    }
    byId('connection').textContent='API conectada · '+tenant;render();
  }catch(e){if(generation===requestGeneration){error(e.message);byId('connection').textContent='Error de conexión o permisos';}}
  finally{if(generation===requestGeneration){byId('loading').hidden=true;byId('refresh').disabled=false;}}
}
function resetSession(){
  sessionGeneration++;
  requestGeneration++;
  credential='';tenant='';base='';rows=[];offset=0;nextOffset=null;view='overview';notice();
  for(const b of document.querySelectorAll('[data-view]')) b.setAttribute('aria-current',String(b.dataset.view===view));
  byId('filter').value='';
  byId('view-title').textContent=titles[view];
  byId('page-label').textContent='Sin resultados';
  byId('previous').disabled=true;byId('next').disabled=true;
  byId('loading').hidden=true;byId('refresh').disabled=false;
  byId('cluster-count').textContent='—';byId('online-count').textContent='—';
  byId('connection').textContent='Sin conexión';
  byId('admin-action').selectedIndex=0;adminRender();
  byId('operation').selectedIndex=0;operationRender();byId('operation-status').textContent='';
  for(const id of ['operation-form','admin-form']) byId(id).querySelector('button').disabled=false;
  error();render();
}
byId('connect-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const suppliedCredential=byId('credential').value;
  byId('credential').value='';
  resetSession();
  try{
    if(!byId('api').value.trim())throw new Error('Indica la dirección de tu motor de la API (por ejemplo http://127.0.0.1:8000).');
    if(!byId('tenant').value.trim())throw new Error('Indica la organización.');
    const url=new URL(byId('api').value.trim());
    if(url.protocol!=='https:' && !(url.protocol==='http:' && ['127.0.0.1','localhost','[::1]'].includes(url.hostname)))throw new Error('La API remota requiere HTTPS.');
    if(url.username||url.password||url.search||url.hash)throw new Error('Usa una URL de API sin credenciales ni parámetros.');
    base=url.href.replace(/\/$/,'');tenant=byId('tenant').value.trim();credential=suppliedCredential;
    await refresh();
  }catch(e){error(e.message);}
});
byId('disconnect').addEventListener('click',()=>{resetSession();byId('credential').value='';});
document.querySelectorAll('[data-view]').forEach(button=>button.addEventListener('click',()=>{view=button.dataset.view;offset=0;document.querySelectorAll('[data-view]').forEach(b=>b.setAttribute('aria-current',String(b===button)));refresh();}));
byId('filter').addEventListener('input',render);byId('refresh').addEventListener('click',refresh);
byId('previous').addEventListener('click',()=>{offset=Math.max(0,offset-50);refresh();});byId('next').addEventListener('click',()=>{if(nextOffset!==null){offset=nextOffset;refresh();}});
const targetFields = [
  ['cluster_id', 'Clúster'], ['workload', 'Workload'],
  ['namespace', 'Namespace'], ['pod_name', 'Pod'], ['container_name', 'Contenedor']
];
const operationFields = {
  'agents/register': [
    ['cluster_id', 'Identificador del clúster'], ['cloud_provider', 'Proveedor', ['gcp', 'azure', 'other']],
    ['execution_mode', 'Modo', ['OBSERVE_ONLY', 'ASSISTED', 'AUTOMATED']]
  ],
  rightsizing: [...targetFields, ['current.cpu_request_millicores', 'CPU solicitada (millicores)', 'number'],
    ['current.cpu_limit_millicores', 'Límite de CPU (millicores)', 'number'],
    ['current.memory_request_mib', 'Memoria solicitada (MiB)', 'number'],
    ['current.memory_limit_mib', 'Límite de memoria (MiB)', 'number']],
  predictions: targetFields,
  'predictions/observe': [['id','Identificador de la predicción'],['timestamp','Instante observado (Unix, segundos)','number'],
    ['observed_demand','Demanda observada (unidad de la predicción)','number']],
  'predictions/backtest': targetFields,
  'consolidation/plans': [['cluster_id', 'Identificador del clúster'], ['mode', 'Modo', ['observe-only', 'assisted']],
    ['execution_strategy', 'Ejecución', ['empty-only', 'stateless-eviction']],
    ['nodes', 'Inventario de nodos (.json)', 'file']],
  'finops/import': [['provider', 'Proveedor', ['gcp', 'azure', 'focus']], ['records', 'Registros (.json)', 'file']],
  'finops/reconcile': [['invoice', 'Factura (.json)', 'file']],
  'licenses/revoke': [['id', 'Licencia'], ['version', 'Versión', 'number'], ['reason', 'Motivo']],
  'licenses/activate': [['license', 'Licencia firmada']]
};
operationFields['billing/checkout'] = [['plan', 'Plan del catálogo'], ['request_id', 'Referencia de la operación']];
byId('operation').add(new Option('Abrir pago en Stripe', 'billing/checkout'));
const telemetryOperations = new Set(['rightsizing', 'predictions', 'predictions/backtest']);
function operationRender(){
  const host = byId('operation-fields');
  host.replaceChildren();
  for(const [name, title, type = 'text'] of operationFields[byId('operation').value]){
    const label = document.createElement('label');
    label.textContent = title;
    const input = document.createElement(Array.isArray(type) ? 'select' : 'input');
    input.name = name;
    if(Array.isArray(type)){
      for(const value of type) input.add(new Option(value, value));
    }else{
      input.type = type;
      if(type === 'file') input.accept = '.json,application/json';
      if(type === 'number'){ input.min = name === 'observed_demand' ? '0' : '1'; input.step = 'any'; }
    }
    label.append(input);
    host.append(label);
  }
  byId('payload').value = '';
  byId('operation-json').open = false;
  byId('checkout-link').hidden = true;
  byId('checkout-link').removeAttribute('href');
  if(byId('operation').value === 'billing/checkout'){
    host.querySelector('[name=request_id]').value = crypto.randomUUID();
  }
}
async function operationPayload(route){
  const raw = byId('payload').value.trim();
  if(byId('operation-json').open && raw) return JSON.parse(raw);
  const payload = telemetryOperations.has(route) ? {source: 'telemetry'} : {};
  for(const input of byId('operation-fields').querySelectorAll('input,select')){
    if(!input.value || (input.type === 'number' && !input.validity.valid)){
      throw new Error('Completa el campo ' + input.parentElement.firstChild.textContent + '.');
    }
    if(input.type === 'file' && input.files[0].size > 1048576){
      throw new Error('El archivo supera el límite de 1 MiB.');
    }
    const value = input.type === 'file' ? JSON.parse(await input.files[0].text())
      : input.type === 'number' ? input.valueAsNumber : input.value.trim();
    const [root, child] = input.name.split('.');
    if(child) (payload[root] ??= {})[child] = value;
    else payload[root] = value;
  }
  return payload;
}
byId('operation').addEventListener('change', operationRender);
operationRender();
byId('operation-form').addEventListener('submit', async event => {
  event.preventDefault();
  error();
  const button = event.target.querySelector('button');
  const generation = sessionGeneration;
  button.disabled = true;
  byId('operation-status').textContent = 'Validando…';
  byId('checkout-link').hidden = true;
  byId('checkout-link').removeAttribute('href');
  try{
    const route = byId('operation').value;
    const payload = await operationPayload(route);
    if(!payload || Array.isArray(payload) || typeof payload !== 'object') throw new Error('La solicitud debe ser un objeto JSON.');
    if(generation !== sessionGeneration) return;
    const result = await api(route, payload);
    if(generation !== sessionGeneration) return;
    if(route === 'billing/checkout'){
      const link = byId('checkout-link');
      link.hidden = true;
      link.removeAttribute('href');
      if(result.checkout_url){
        const url = new URL(result.checkout_url);
        if(url.origin !== 'https://checkout.stripe.com') throw new Error('Destino de pago inválido.');
        link.href = url.href;
        link.hidden = false;
      }
      byId('operation-status').textContent = `Stripe · ${result.livemode ? 'Producción' : 'Prueba'} · ${result.status}`;
    }else{
      byId('operation-status').textContent = (isSample(result) ? 'DATOS DE EJEMPLO (no es una medición ni una factura)\n' : '') + JSON.stringify(result, null, 2);
    }
    await refresh();
  }catch(e){
    if(generation !== sessionGeneration) return;
    error(e.message);
    byId('operation-status').textContent = 'Operación rechazada.';
  }finally{
    if(generation === sessionGeneration) button.disabled = false;
  }
});

function renderCharts(visible){
  const host=byId('charts');host.replaceChildren();
  const series=new Map();
  function add(unit,label,value){
    if(value===null||value===undefined||!Number.isFinite(Number(value)))return;
    if(!series.has(unit))series.set(unit,[]);
    series.get(unit).push({label,value:Number(value)});
  }
  for(const row of visible){
    const label=row.workload||row.cluster_id||row.id||row.group||'Registro';
    if(view==='predictions'){
      const unit=row.provenance?.demand_metric||'Demanda (unidad suministrada)';
      add(unit,label+' · predicción',row.predicted_demand);
      add(unit,label+' · observación',row.observed_demand);
    }
    if(view==='rightsizing'){
      add('CPU millicores',label+' · p95 observado',row.observed?.cpu_p95_millicores);
      add('CPU millicores',label+' · request recomendado',row.recommendation?.cpu_request_millicores);
      add('Memoria MiB',label+' · p99 observado',row.observed?.memory_p99_mib);
      add('Memoria MiB',label+' · request recomendado',row.recommendation?.memory_request_mib);
    }
    if(view==='finops/costs')add('Costo facturado '+row.currency,label,row.billed_cost);
  }
  for(const [unit,points] of series){
    const figure=document.createElement('figure');figure.className='data-chart';
    const title=document.createElement('figcaption');title.textContent=unit+' · página y filtro actuales';figure.append(title);
    const min=Math.min(0,...points.map(p=>p.value)), max=Math.max(1,...points.map(p=>p.value));
    for(const point of points){
      const line=document.createElement('label');line.textContent=point.label;
      const meter=document.createElement('meter');meter.min=min;meter.max=max;meter.value=point.value;meter.setAttribute('aria-label',point.label);
      const value=document.createElement('span');value.textContent=point.value.toLocaleString(undefined,{maximumFractionDigits:3});
      line.append(meter,value);figure.append(line);
    }
    host.append(figure);
  }
}

const adminFields={
  users:[['id','Identificador','text'],['display_name','Nombre visible','text'],['role','Rol',['viewer','operator','approver','owner']]],
  'users/update':[['id','Identificador','text'],['display_name','Nuevo nombre visible','text'],['role','Rol',['viewer','operator','approver','owner']],['status','Estado',['active','disabled']],['version','Versión actual','number']],
  'users/credentials':[['id','Identificador de usuario','text'],['expires_in_days','Vigencia en días','number',30]],
  policies:[['cluster_id','Cluster','text'],['execution_mode','Modo',['OBSERVE_ONLY','ASSISTED','AUTOMATED']],['slo_p99_ms','SLO p99 (ms)','number',200],['min_replicas','Réplicas mínimas','number',2],['max_replicas','Réplicas máximas','number',50],['enable_prewarm','Prewarm','checkbox'],['enable_spot_drain','Spot drain','checkbox']],
  'maintenance/retention':[['days','Conservar últimos días','number',90],['dry_run','Solo vista previa (sin eliminar)','checkbox',true]]
};
function adminRender(){
  const host=byId('admin-fields');host.replaceChildren();byId('admin-result').textContent='';byId('admin-status').textContent='';
  for(const [name,title,type,value] of adminFields[byId('admin-action').value]){
    const label=document.createElement('label');label.textContent=title;
    const input=document.createElement(Array.isArray(type)?'select':'input');input.name=name;input.id=name==='status'?'admin-user-status':'admin-'+name;
    const partial=byId('admin-action').value==='users/update' && ['display_name','role','status'].includes(name);
    if(Array.isArray(type)){
      if(partial)input.add(new Option('Conservar actual',''));
      for(const option of type)input.add(new Option(option,option));
    }else{
      input.type=type;
      if(type==='checkbox')input.checked=Boolean(value);
      else{input.required=!partial;input.value=value??'';if(partial)input.placeholder='Conservar actual';if(type==='number'){input.min='1';input.step='1';}}
    }
    label.append(input);host.append(label);
  }
}
byId('admin-action').addEventListener('change',adminRender);adminRender();
byId('admin-form').addEventListener('submit',async event=>{
  event.preventDefault();const button=event.target.querySelector('button');button.disabled=true;byId('admin-result').textContent='';byId('admin-status').textContent='Procesando…';
  const generation=sessionGeneration;
  const payload={};
  for(const input of byId('admin-fields').querySelectorAll('input,select')){
    if(input.value==='' && !input.required && input.type!=='checkbox')continue;
    payload[input.name]=input.type==='checkbox'?input.checked:input.type==='number'?Number(input.value):input.value;
  }
  if(byId('admin-action').value==='users/update' && !['display_name','role','status'].some(name=>name in payload)){
    byId('admin-status').textContent='Selecciona al menos un cambio.';button.disabled=false;return;
  }
  try{const result=await api(byId('admin-action').value,payload);if(generation!==sessionGeneration)return;byId('admin-status').textContent=result.api_key?'Guarda la credencial: se muestra una sola vez.':(isSample(result)?'Operación completada (datos de ejemplo)':'Operación completada');byId('admin-result').textContent=JSON.stringify(result,null,2);await refresh();}catch(e){if(generation===sessionGeneration)byId('admin-status').textContent=e.message;}finally{if(generation===sessionGeneration)button.disabled=false;}
});
