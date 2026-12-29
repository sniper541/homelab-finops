FROM node:22-alpine AS build

WORKDIR /app

COPY package*.json ./
RUN npm ci

COPY . .

ARG VITE_API_BASE_URL=https://api.sniper541.com
ARG VITE_REGISTRATION_ENABLED=false
ARG VITE_NATIVE_LOGIN_PILOT=disabled
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
ENV VITE_REGISTRATION_ENABLED=$VITE_REGISTRATION_ENABLED
ENV VITE_NATIVE_LOGIN_PILOT=$VITE_NATIVE_LOGIN_PILOT

RUN npm test
RUN npm run build

# Official stable 1.30.9. Refresh the digest with a reviewed security update.
FROM nginx:stable-alpine@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce

RUN apk upgrade --no-cache

COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=build /app/dist /usr/share/nginx/html

RUN chown -R nginx:nginx /usr/share/nginx/html /var/cache/nginx /var/log/nginx /etc/nginx/conf.d \
    && touch /var/run/nginx.pid \
    && chown nginx:nginx /var/run/nginx.pid

USER nginx

EXPOSE 8080

CMD ["nginx", "-g", "daemon off;"]
