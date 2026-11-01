# Service Impact Store

Prototype telecom service impact store (NetBox + ServiceNow → MongoDB assurance graph → impact, outage events, freshness, RAG estimates).

**Status:** planning only. No application code yet. The change `add-service-impact-store` holds the proposal, six capability specs, design, tasks and `assessment.md` under `openspec/changes/add-service-impact-store/`.

## Review the plan

Start with `openspec/changes/add-service-impact-store/`:
`proposal.md` → `specs/*/spec.md` → `design.md` → `tasks.md` → `assessment.md`

## Set up on an Ubuntu server

```bash
# Node.js 20+ (for the OpenSpec CLI and Claude Code)
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt-get install -y nodejs git

# Tooling
sudo npm install -g @fission-ai/openspec @anthropic-ai/claude-code

# Needed later by the implementation (design D1, D2)
sudo apt-get install -y docker.io docker-compose-v2
curl -LsSf https://astral.sh/uv/install.sh | sh

git clone https://github.com/<your-user>/service-impact-store.git
cd service-impact-store
openspec validate add-service-impact-store --strict
```

## Implement

Run `claude` in the repo, then `/opsx:apply` to work through `tasks.md`. Implementation will add the Python service, `docker-compose.yml` (MongoDB Atlas Local) and mock NetBox/ServiceNow servers, after which `docker compose up` will start the stack.
