FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm install --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginx:alpine
ENV TZ=Asia/Shanghai
RUN ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone

COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY nginx-limits.conf /etc/nginx/conf.d/00-limits.conf
# app-common.conf 由 server 块 include，不能放进 conf.d（那里的内容按 http 块解析）
COPY app-common.conf /etc/nginx/app-common.conf
COPY nginx-tls.conf.template /etc/nginx/nginx-tls.conf.template
COPY docker-entrypoint.sh /docker-entrypoint-tls.sh
RUN chmod +x /docker-entrypoint-tls.sh && mkdir -p /var/www/certbot /etc/nginx/certs

EXPOSE 80 443
ENTRYPOINT ["/docker-entrypoint-tls.sh"]
