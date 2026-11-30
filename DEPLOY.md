# Deploy — inventoryw na VM (Oracle Linux + Cloudflare)

Fluxo: usuário → Cloudflare (HTTPS) → nginx (:443 na VM, certs do host) → app (:8080, só rede interna).

## 1. Docker na VM

```bash
sudo dnf -y install dnf-plugins-core
sudo dnf config-manager --add-repo https://download.docker.com/linux/oracle/docker-ce.repo
sudo dnf install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
```

Fonte: [Install Docker Engine on Oracle Linux](https://docs.docker.com/engine/install/oraclelinux/).

## 2. Rede

- `firewalld`: `sudo firewall-cmd --permanent --add-service=http --add-service=https && sudo firewall-cmd --reload`
- Se a VM for OCI: libere as portas 80 e 443 no security list / NSG da subnet.
- Cloudflare: registro A do domínio → IP da VM, proxy **ligado** (nuvem laranja),
  modo SSL/TLS **Full (strict)**.

## 3. Código e `.env`

```bash
git clone <seu-repo> inventoryw && cd inventoryw
cp .env.example .env
nano .env   # LITELLM_API_KEY, ADMIN_PASSWORD (obrigatorias)
mkdir -p data
```

## 3b. Certificados

Salve os dois arquivos no host (nomes exatos que o `nginx.conf` espera):

```bash
sudo mkdir -p /etc/nginx/certs
# copie inventoryw.crt e inventoryw.key para la, depois:
sudo chmod 644 /etc/nginx/certs/inventoryw.crt
sudo chmod 600 /etc/nginx/certs/inventoryw.key
ls -l /etc/nginx/certs
```

O compose monta essa pasta no container do nginx (somente leitura).

A VM precisa alcançar o `LITELLM_BASE_URL` (teste com `curl`).

## 4. Subir

```bash
docker compose up -d --build
docker compose ps        # app deve estar "healthy"
docker compose logs -f   # acompanha o boot
```

Acesse `https://seu-dominio` → login `admin` + `ADMIN_PASSWORD`.

## 5. Rotina

```bash
docker compose up -d --build   # atualiza apos git pull
docker compose down            # para tudo
```

- Banco e backups ficam em `./data/` (fora do git). Inclua essa pasta no seu backup.
- Se as portas 80/443 já estiverem ocupadas no host:
  `NGINX_PORT=8080 NGINX_SSL_PORT=8443 docker compose up -d`
  (ou reuse o `nginx.conf` no nginx do host apontando para o app).

## 6. Problemas comuns

| Sintoma | Causa provável |
|---|---|
| `ADMIN_PASSWORD nao definida` no log | `.env` faltando ou sem a senha |
| nginx não sobe: `cannot load certificate` | arquivos fora de `/etc/nginx/certs` ou com outro nome |
| nginx não sobe: `permission denied` no `.key` | permissões da chave (use `chmod 600`) |
| Página carrega mas não responde | WebSocket bloqueado — confira o `nginx.conf` |
| Upload de foto falha | `client_max_body_size` — já está em 50m |
| Erro de LLM/timeout | VM sem rota para o `LITELLM_BASE_URL` |
