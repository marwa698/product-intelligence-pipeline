# Deploying to Azure (one Ubuntu VM + Docker Compose)

Everything runs on ONE Azure VM: Airflow (scheduler, worker, API server), MySQL warehouse, Postgres, Redis,
the Streamlit dashboard, the FastAPI service and (optionally) Caddy for HTTPS. Nothing runs on your laptop.

> Status: the steps below follow the Azure and Docker documentation; the full stack has been tested with
> pytest (including a real headless browser) but **not yet on a real Azure VM**. Use the checklist at the end.

## 0. What to know about Azure for Students first
* The offer gives **$100 credit for 12 months** and needs no credit card. A VM size that is "available" differs from
  one student to another (allowed regions, quota, capacity).
* A `Standard_B2ms` (2 vCPU, 8 GB) costs about **$61 per month** for Linux in East US (compute only; disk and public IP
  are extra). Running it 24/7 would use most of the $100 in about 1.5 months. Use **Stop (deallocate)** when you are
  not demonstrating, or choose a smaller allowed size and test whether the stack fits (`free -h`).
* If a size shows "not available": try another allowed region, another B-series size, remove the availability zone, or
  create the VM from *Portal > Free services > Linux virtual machine*. CLI check:
  `az vm list-skus --location <region> --size Standard_B --output table`.

## 1. Put the code on GitHub
Push the project to a (private) GitHub repository. `.env` and `data/sessions/` are in `.gitignore`: never commit them.

## 2. Create the VM (Azure Portal)
| Setting | Value |
|---|---|
| Image | Ubuntu Server 24.04 LTS (or 22.04) |
| Size | Standard_B2ms (2 vCPU, 8 GB) if your subscription allows it |
| Authentication | SSH public key |
| OS disk | 64 GB Standard SSD |
| Public IP | **Static** (otherwise it changes after every Stop) |

**Inbound ports (Network security group)**

| Port | Open to | Why |
|---|---|---|
| 22 | My IP only | SSH |
| 80, 443 | Anyone | HTTPS dashboard + API (profile `https`) |
| 8501 | Anyone | only if you run WITHOUT https (plain HTTP test) |
| 8080 | My IP only | Airflow web UI (or use an SSH tunnel) |

**Never open:** 3307 (MySQL), 5432 (Postgres), 6379 (Redis), 5555 (Flower), 8000 (API, reached through Caddy).

## 3. Prepare the VM
```bash
ssh azureuser@<VM-PUBLIC-IP>
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER && newgrp docker
docker compose version

# swap file: a safety net for Chromium + Airflow on 8 GB
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

## 4. Get the project and configure it
```bash
git clone https://github.com/<you>/product-intelligence-pipeline.git && cd product-intelligence-pipeline
cp .env.example .env
nano .env
```
Fill in `.env`:
* `DB_PASSWORD`, `DB_ROOT_PASSWORD`: long random values.
* `AIRFLOW_UID`: output of `id -u`.
* `FERNET_KEY`: `docker run --rm python:3.12-slim sh -c "pip -q install cryptography && python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'"`
* `_AIRFLOW_WWW_USER_PASSWORD`: your own Airflow password (the default `airflow` is not safe on the internet).
* `DASHBOARD_PASSWORD`: protects the Sources page.
* `SCRAPE_LIMIT=20` for a first quick test, then `0` for the full 1,000 books (about 35 minutes).
* Optional: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, and `SCRAPER_*` logins for websites that need one.

## 5. HTTPS name (recommended: the dashboard password travels over the network)
Create a free name at duckdns.org that points to the VM's static IP (for example `myproject.duckdns.org`), then put
`DOMAIN=myproject.duckdns.org` in `.env`. Caddy then gets and renews the certificate automatically.

## 6. Start everything
```bash
docker compose --profile https build        # first build takes several minutes (Airflow image + Chromium twice)
docker compose --profile https up -d        # without a domain use:  docker compose up -d
docker compose ps                           # wait until the services are healthy
```
Open:
* Dashboard: `https://<domain>` (or `http://<VM-IP>:8501` without https)
* API docs: `https://<domain>/api/docs`
* Airflow: `http://<VM-IP>:8080` (user `airflow`, password from `.env`) > trigger `product_intelligence_pipeline`

The DAG then runs every day by itself (`PIPELINE_SCHEDULE`, default 00:00 UTC) **as long as the VM is running**.

## 7. Daily operation
```bash
git pull && docker compose --profile https build && docker compose --profile https up -d   # update
docker compose logs -f airflow-worker                                                       # watch a run
docker exec warehouse-db sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" products_db' > backup_$(date +%F).sql
```
Websites that need a login/captcha session: run `python -m scraper.save_session ...` on your own computer (it opens a
window), then copy the file: `scp data/sessions/shop.json azureuser@<VM-IP>:~/product-intelligence-pipeline/data/sessions/`.

## 8. Cost control
* Portal > the VM > **Stop** (deallocate): compute billing stops; the disk and the static IP are still billed.
* Watch *Cost Management* in the portal. Delete the whole **resource group** when the project is finished.

## 9. First-deployment checklist
- [ ] `docker compose ps` shows no restarting container; `free -h` shows memory left while a browser source runs.
- [ ] Trigger the DAG with `SCRAPE_LIMIT=20`: `pipeline_run_log` shows `success`.
- [ ] Dashboard Overview shows data; the Sources page asks for the password.
- [ ] From your laptop, `telnet <VM-IP> 3307` and `... 5432` / `6379` do NOT connect.
- [ ] Add a JavaScript source with *Real browser* and press **Test**.
