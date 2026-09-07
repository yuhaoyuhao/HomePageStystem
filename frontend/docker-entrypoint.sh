#!/bin/sh
# 挂载了证书就自动开 HTTPS：把 443 server 加进来，并把 80 改成跳转。
# 没有证书时保持纯 HTTP，容器照常可用（内网/试用场景）。
set -e

CERT=/etc/nginx/certs/fullchain.pem
KEY=/etc/nginx/certs/privkey.pem

if [ -f "$CERT" ] && [ -f "$KEY" ]; then
  echo "[entrypoint] 检测到 TLS 证书，启用 HTTPS"
  cp /etc/nginx/nginx-tls.conf.template /etc/nginx/conf.d/tls.conf
  cat > /etc/nginx/conf.d/default.conf <<'EOF'
server {
    listen 80;
    server_name _;

    location /.well-known/acme-challenge/ {
        root /var/www/certbot;
    }
    location / {
        return 301 https://$host$request_uri;
    }
}
EOF
else
  echo "[entrypoint] 未挂载证书，仅提供 HTTP（生产环境建议用 ./scripts/deploy.sh --tls <域名> 签发证书）"
fi

exec nginx -g 'daemon off;'
