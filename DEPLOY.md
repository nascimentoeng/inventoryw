# Deploy — inventoryw na VM (Oracle Linux + nginx do host + Cloudflare)

Fluxo: usuário → Cloudflare (HTTPS) → nginx do host (:443, certs em
`/etc/nginx/certs`) → app (`127.0.0.1:8090`, só localhost).

## 1. Docker na VM

```bash
sudo dnf -y install dnf-plugins-core
sudo dnf config-manager --add-repo https://download.docker.com/linux/oracle/docker-ce.repo
sudo dnf install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
```

Fonte: [Install Docker Engine on Oracle Linux](https://docs.docker.com/engine/install/oraclelinux/).

## 2. Rede

- `firewalld` já libera `http`/`https` (confira com `sudo firewall-cmd --list-all`).
- Se a VM for OCI: portas 80 e 443 liberadas no security list / NSG da subnet.
- Cloudflare: registro A do domínio → IP da VM, proxy **ligado** (nuvem laranja),
  modo SSL/TLS **Full (strict)**.
- SELinux (Oracle Linux bloqueia proxy por padrão):
  `sudo setsebool -P httpd_can_network_connect 1`

## 3. Código e `.env`

```bash
git clone <seu-repo> inventoryw && cd inventoryw
cp .env.example .env
nano .env   # LITELLM_API_KEY, ADMIN_PASSWORD (obrigatorias)
mkdir -p data
```

A VM precisa alcançar o `LITELLM_BASE_URL` (teste com `curl`).

## 3b. Certificados

Salve os dois arquivos no host (nomes exatos que o `nginx-host.conf` espera):

```bash
sudo mkdir -p /etc/nginx/certs
# copie inventoryw.crt e inventoryw.key para la, depois:
sudo chmod 644 /etc/nginx/certs/inventoryw.crt
sudo chmod 600 /etc/nginx/certs/inventoryw.key
ls -l /etc/nginx/certs
```

## 4. Subir o app

```bash
docker compose up -d --build
docker compose ps        # app deve estar "healthy"
docker compose logs -f   # acompanha o boot
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8090/   # espera 401
```

## 5. Plugar no nginx do host

```bash
sudo cp nginx-host.conf /etc/nginx/conf.d/inventoryw.conf
sudo nano /etc/nginx/conf.d/inventoryw.conf   # troque SEU-DOMINIO-INVENTORYW
sudo nginx -t && sudo systemctl reload nginx
```

Acesse `https://seu-dominio` → login `admin` + `ADMIN_PASSWORD`.

## 6. Rotina

```bash
docker compose up -d --build   # atualiza apos git pull
docker compose down            # para tudo
```

- Banco e backups ficam em `./data/` (fora do git). Inclua essa pasta no seu backup.

## 7. Problemas comuns

| Sintoma | Causa provável |
|---|---|
| `ADMIN_PASSWORD nao definida` no log | `.env` faltando ou sem a senha |
| `nginx -t` falha: `cannot load certificate` | arquivos fora de `/etc/nginx/certs` ou com outro nome |
| `nginx -t` falha: `permission denied` no `.key` | permissões da chave (use `chmod 600`) |
| 502 Bad Gateway do nginx | app fora do ar (`docker compose ps`) ou SELinux (`setsebool` acima) |
| Página carrega mas não responde | WebSocket bloqueado — confira o bloco `location /` |
| Upload de foto falha | `client_max_body_size` — já está em 50m |
| Erro de LLM/timeout | VM sem rota para o `LITELLM_BASE_URL` |
