# Inventory Gerdau Whitby — OCR de etiquetas Vesuvius

App de inventário: fotografa etiquetas, extrai `item_number`, `box_number` e
`quantity` com OCR (Tesseract) + LLM, valida contra o catálogo GAW Whitby e
salva num banco local com tela de administração.

## Estrutura

- `app_v2_ui_en_v6.py` — interface web (NiceGUI): aba SCAN + aba ADMIN.
- `llm_client.py` — extração via LLM, normalização e validação (item/box/qty).
- `db.py` — banco JSON local com escrita atômica e backup rotativo.
- `catalog_gaw_whitby.json` — catálogo v1.5 (códigos, formatos de box, regras).
- `test_llm.py` — teste manual da API (chamada real, fora da suite).
- `tests/` — suite automatizada (pytest, sem rede).

## Setup

Pré-requisito: Tesseract instalado no sistema (`tesseract --version`).

```bash
python3 -m venv venv
venv/bin/pip install -r requirements-dev.txt
cp .env.example .env
# edite o .env: LITELLM_API_KEY e ADMIN_PASSWORD
```

## Uso

```bash
venv/bin/python app_v2_ui_en_v6.py
# abre em http://localhost:8080 — login: admin / ADMIN_PASSWORD do .env
```

Variáveis do `.env`:

| Var | Obrigatória | Padrão |
|---|---|---|
| `LITELLM_BASE_URL` | não | `https://lite.nascimentovinicius.dev/v1` |
| `LITELLM_API_KEY` | sim | — |
| `LITELLM_MODEL` | não | Llama-3.3-70B no Cloudflare |
| `ADMIN_PASSWORD` | sim | o app não sobe sem ela |
| `LLM_TIMEOUT` / `LLM_MAX_RETRIES` | não | `60` / `3` |
| `HOST` / `PORT` | não | `0.0.0.0` / `8080` |

## Testes

```bash
venv/bin/python -m pytest tests/ -q
```

## Deploy

Ver [DEPLOY.md](DEPLOY.md) — Docker Compose + nginx do host atrás do Cloudflare (Oracle Linux).

## Notas de deploy (VM)

- O login é HTTP Basic: atrás de reverso com HTTPS, ou pelo menos em rede
  privada — sem TLS a senha trafega em claro.
- O banco (`resultados_gaw.json`) e os `backups/` são dados locais e ficam
  fora do git (ver `.gitignore`).
- Nunca commite o `.env`.
