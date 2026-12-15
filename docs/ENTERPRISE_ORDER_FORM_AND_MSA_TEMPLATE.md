# Enterprise Order Form & Master Services Agreement (MSA) Template

<!-- status-notice -->
> **Template, not reviewed by a lawyer, and not an offer (notice added 2026-11-15).** The support levels, the savings
> guarantee and the indemnity that earlier versions contained were removed on 2026-12-14: none is offered
> ([COMMERCIAL.md](COMMERCIAL.md), [SUPPORT.md](SUPPORT.md)). The software is Beta; observe-only is the supported use
> ([STATUS.md](STATUS.md)). It asserts no SOC 2, ISO 27001, HIPAA or GDPR certification or compliance.

This document provides the standard legal and procurement agreement template for **KubeCost Auto-HPA** commercial licenses, enterprise support subscriptions, and assisted Proof of Concept (POC) agreements.

---

## Part 1: Enterprise Order Form (Sample)

| Order Form Field | Enterprise Customer Specification |
|---|---|
| **Customer Legal Name:** | `[Customer Company Legal Entity, Inc.]` |
| **Customer Contact & Email:** | `[Name, Title, Email]` |
| **Billing Address:** | `[Company Billing Address]` |
| **Subscription Tier:** | `[ Edition and price to be agreed; indicative list prices only ]` |
| **Licensed Node Capacity:** | `[ e.g., 150 Kubernetes Nodes ]` |
| **Initial Term:** | `[ 12 Months / Annual Subscription ]` |
| **Billing Frequency:** | `[ Annual in Advance / Net 30 ]` |
| **Effective Date:** | `[ Date ]` |
| **Included Support:** | `[ Business-hours email support; response targets agreed in writing; no SLA credits, no 24/7 coverage ]` |
| **Deployment Model:** | Self-hosted inside Customer's GKE or AKS clusters (AWS/EKS is out of scope) |

---

## Part 2: Master Services & Software License Agreement (MSA)

### 1. Definitions
- **"Software"** means the KubeCost Auto-HPA software system, including the Kubernetes Operator, the Python engine API, associated Helm charts and container images.
- **"Customer Environment"** means the private cloud VPCs, Kubernetes clusters, and compute nodes owned or managed by Customer.
- **"Node"** means any virtual machine or bare-metal server registered as a worker node within a Kubernetes cluster managed by the Software.

---

### 2. Commercial License Grant
Subject to the terms of this Agreement, Licensor grants to Customer a non-exclusive, non-transferable, worldwide commercial license during the Subscription Term to install, execute, and operate the Software solely within Customer Environments up to the licensed Node capacity specified on the applicable Order Form.

---

### 3. Data Privacy
Licensor states that:
1. In its default installation the Software runs within Customer's Kubernetes clusters and sends no telemetry to Licensor.
2. Optional integrations (for example audit shipping, alert webhooks or payment providers) send data only to endpoints Customer configures.
3. Customer retains ownership of its Prometheus metrics, financial data and application workloads.

---

### 4. Support
Licensor provides best-effort technical support by email during business hours. Response targets, if any, are agreed in
writing per order. No service-level agreement, service credits, on-call or 24/7 coverage are offered.

---

### 5. Intellectual Property
The Software is licensed under Apache-2.0. Licensor gives no intellectual-property indemnification.

---

### 6. No Savings or Performance Guarantee
Licensor does not guarantee any cost saving, return on investment or performance outcome. No saving produced by the
Software has been reconciled against a provider invoice ([STATUS.md](STATUS.md)).

---

### 7. Limitation of Liability
Except for breaches of confidentiality, neither party's aggregate liability under this Agreement shall exceed the total fees paid or payable by Customer under the applicable Order Form during the twelve (12) month period preceding the incident.

---

### 8. Signatures

**For Licensor:**  
Signature: __________________________  
Name: Santiago de la Carrera  
Title: Maintainer & Commercial Lead  
Date: _______________________________  

**For Customer:**  
Signature: __________________________  
Name: _______________________________  
Title: ________________________________  
Date: _______________________________  
