FROM node:24-bookworm-slim AS build

WORKDIR /app

# 国内机房访问 registry.npmjs.org 极慢；构建期切到 npmmirror
RUN npm config set registry https://registry.npmmirror.com

COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci --prefer-offline --no-audit --no-fund

# 仅复制构建必需文件，避免改动 nginx.conf / README / lint 配置等导致 npm run build 缓存失效
COPY index.html vite.config.ts tsconfig.json tsconfig.app.json tsconfig.node.json ./
COPY public ./public
COPY src ./src
# 生产构建默认同域相对路径（空字符串）；可由 compose build-arg 覆盖
ARG VITE_API_BASE=
ENV VITE_API_BASE=$VITE_API_BASE
RUN npm run build

FROM nginx:1.27-alpine

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 80
