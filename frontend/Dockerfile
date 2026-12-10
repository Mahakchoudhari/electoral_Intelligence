FROM node:22-alpine AS build

WORKDIR /app/frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend ./

# Railway passes service variables as build args when declared with ARG
ARG VITE_API_URL
ARG VITE_GRAPHQL_API
ARG VITE_CALLER_API_URL

ENV VITE_API_URL=${VITE_API_URL} \
    VITE_GRAPHQL_API=${VITE_GRAPHQL_API} \
    VITE_CALLER_API_URL=${VITE_CALLER_API_URL}

RUN npm run build

FROM nginx:1.27-alpine

ENV PORT=8080 \
    NGINX_ENVSUBST_FILTER=PORT

COPY frontend/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/frontend/dist /usr/share/nginx/html

EXPOSE 8080

CMD ["nginx", "-g", "daemon off;"]
