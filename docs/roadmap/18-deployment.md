# Phase 18: Deployment, environments and CI/CD

> Status: **Proposed** · Depends on: 04 (can start once auth exists) · Estimated effort: 1 week

## 1. Goal

Repeatable, automated deployments to staging and production in India, with zero-downtime releases, safe migrations and rollback.

## 2. Requirements

**Functional**
- Environments: `local`, `preview` (per PR, optional), `staging`, `production`.
- Deploy web, API, worker, connector gateway; run migrations.
- Custom domain + TLS (e.g., `app.<domain>`, `api.<domain>`).

**Non-functional**
- Infrastructure as code; no click-ops.
- Zero-downtime deploys; rollback in < 5 minutes.
- Data in India region; backups with point-in-time recovery.
- Cost-conscious at the start, able to grow without re-platforming.

## 3. Tech stack

| Concern | Start (lean) | Grow (scale) |
| --- | --- | --- |
| Containers | Docker multi-stage images (Python slim + uv; static web build) | same |
| Compute | **Google Cloud Run** (`asia-south1`) or **AWS ECS Fargate** (`ap-south-1`) | Kubernetes (GKE/EKS) only when needed |
| Web hosting | Static build on **Cloudflare Pages** or S3 + CloudFront | same |
| Database | Managed Postgres: **Cloud SQL** / **RDS** / **Neon** (India region) with PITR | read replicas, larger tiers |
| Redis | Memorystore / ElastiCache / Upstash | cluster |
| Temporal | **Temporal Cloud** (no ops) | self-host on K8s if cost requires |
| Object storage | S3 / GCS / R2 | lifecycle tiers |
| IaC | **Terraform** (or OpenTofu) | modules per environment |
| CI/CD | **GitHub Actions**: build → test → push image (GHCR/ECR/Artifact Registry) → deploy staging → manual approval → prod | progressive delivery |
| Secrets | GCP Secret Manager / AWS Secrets Manager, injected at runtime | KMS rotation |

## 4. Architecture

```
GitHub (main) ─▶ Actions ─▶ images ─▶ staging (auto) ─▶ smoke tests ─▶ prod (approval)
                                  └▶ migration job (Alembic, expand/contract pattern)
Cloudflare (DNS, WAF, CDN) ─▶ web static  |  API (Cloud Run/ECS) ─▶ Postgres, Redis, Temporal Cloud, Storage
Worker service (Cloud Run jobs not suitable for long workers → use always-on min instances or ECS service)
```

- **Expand/contract migrations**: additive change → deploy code → backfill → remove old column in a later release. Never break the running version.
- Worker deploys use Temporal Worker Versioning so in-flight workflows finish on compatible code.

## 5. Implementation steps

1. Dockerfiles for api, worker, gateway; images built only in GitHub Actions (no Docker needed on the dev machine). An optional `infra/docker-compose.dev.yml` can be added later for OrbStack users.
2. Terraform: network, Postgres, Redis, storage, secrets, services, DNS.
3. GitHub Actions deploy pipelines with OIDC to cloud (no long-lived keys).
4. Staging seeded with demo company; prod empty.
5. Health checks, autoscaling rules, min instances for worker.
6. Rollback procedure (previous image tag) and migration safety checklist.
7. Cost alerts and budgets.

## 6. Testing and definition of done

- Merge to `main` deploys to staging automatically; Playwright smoke suite runs against staging.
- Production deploy via approval; rollback rehearsed once.
- Restore from backup into a scratch DB verified.

## 7. Dependencies and prerequisites

- Cloud account (decide GCP vs AWS), domain name, Temporal Cloud account.

## 8. Scalability and extensions

- Per-PR preview environments.
- Multi-region read replicas; dedicated deployments for enterprise or on-prem customers (Helm chart).
- Blue/green or canary releases via the platform's traffic splitting.
