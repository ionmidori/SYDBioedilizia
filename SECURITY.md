# Security Policy & Architecture

This document outlines the security posture and the reporting protocol for **SYD Bioedilizia**. It describes our principles at a high level; implementation details are intentionally left out.

## 🛡️ Security Philosophy

Our architecture follows a strict **3-tier boundary** that minimizes the attack surface. Traffic flows in one direction only, and no tier can be skipped:

1.  **Frontend (Next.js, `web_client/`)**: Presentation and UI state. The browser never talks to AI models, the vector database or privileged Firebase APIs, and the web app holds no Firebase Admin credentials: its server-side routes forward requests to the backend, which verifies the user's ID token.
2.  **Backend (FastAPI, `backend_python/`)**: Business logic, personal data processing, authorization and database access.
3.  **AI orchestration (Google ADK, `backend_python/src/adk/`)**: Reached only through the backend. Tools take the user and session from the server-side context, never from arguments chosen by the model.

---

## 🔐 Identity & Access Management

### 1. Authentication

- **Firebase Authentication** (Google and email/password with an enforced password policy, anti-enumeration error handling and global session revocation). ID tokens are verified server-side, with a revocation check.
- **Passkeys**: WebAuthn/FIDO2 with single-use challenges, a relying party bound to the production domain and signature-counter checks against cloned authenticators.

### 2. Authorization

- **Role-based access control** through verified custom claims on every administrative route; account deletion requires a recent sign-in.
- **Firestore and Storage security rules**: owner-only access to personal data, projects and project media. Data the backend manages (user profiles and preferences, projects, file metadata, rooms) is not writable by clients.
- Every route that receives a resource id checks that the caller owns it.

---

## 🛡️ Bot Protection & Anti-Abuse

- **Firebase App Check** with reCAPTCHA Enterprise on the backend APIs; a forged or invalid attestation is always rejected.
- **Rate limiting and daily quotas** on the expensive operations (chat, AI renders, quote analyses, uploads).

---

## 🌐 Network & Infrastructure

- **Security headers** on frontend and backend responses: HSTS, frame protection, `nosniff`, a restrictive Permissions-Policy and, on the backend, `Cache-Control: no-store`.
- **Content Security Policy** in enforcing mode, with a nonce-based strict policy on authenticated areas.
- **CORS** limited to the production origin.
- The backend middleware order is fixed and covered by tests, so security headers and request IDs reach every response, errors included.

---

## 🛠️ Data Protection

- **Secrets** live only on the server side (Secret Manager / server environment) and are never exposed to the client.
- **Prompt injection defense**: input sanitization, instruction hardening, deterministic code gates on sensitive actions (for example, only the customer's explicit click sends a quote request) and a runtime Google Cloud Model Armor guardrail on every agent.
- **Quotas** are counted atomically to prevent race-condition abuse.
- **Uploaded media** is stored per project and is accessible only to its owner; signed links are issued only for the project's own files.
- **Log redaction**: emails, phone numbers, tokens and raw identifiers are removed from logs, enforced by tests.
- **No agent-driven egress**: AI tools cannot call arbitrary external endpoints; outbound email goes through a transactional outbox with fixed providers, and inbound provider callbacks are authenticated.
- **Input validation** with Zod (frontend) and Pydantic (backend).

---

## 📦 Supply Chain

- **Dependabot** watches the backend, the npm workspace, the Docker image and the GitHub Actions. The backend image installs from a verified lock file.
- **Audits on every pull request**: `npm audit`, `pip-audit` and **CodeQL**.
- **GitHub Actions** use least-privilege permissions and are pinned to full commit SHAs.
- **Protected `main`**: changes land only through pull requests, and the CI checks must pass before a merge.

---

## ⚠️ Reporting a Vulnerability

If you discover a security vulnerability, please do NOT open a public issue. Instead, report it to the security team:

**Email**: [sydbioedilizia@gmail.com]

We commit to:

1.  Acknowledging your report within 24 hours.
2.  Providing a detailed timeline for remediation.
3.  Transparency regarding the impact and fix.

---

## Supported Versions

Only the current production deployment, built from the `main` branch, receives security fixes. There are no maintained older release lines.

---

**Last Updated**: 2026-12-20
