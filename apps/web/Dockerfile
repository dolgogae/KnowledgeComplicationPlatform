FROM node:22-alpine AS dependencies
WORKDIR /workspace
COPY package.json ./
COPY apps/web/package.json apps/web/package.json
COPY apps/obsidian-plugin/package.json apps/obsidian-plugin/package.json
RUN npm install --package-lock=false

FROM dependencies AS builder
COPY apps/web apps/web
RUN npm run build --workspace @group-brain/web

FROM node:22-alpine AS runtime
ENV NODE_ENV=production
WORKDIR /workspace
COPY --from=dependencies /workspace/node_modules node_modules
COPY package.json ./
COPY apps/web/package.json apps/web/package.json
COPY --from=builder /workspace/apps/web/.next apps/web/.next
EXPOSE 3000
CMD ["npm", "run", "start", "--workspace", "@group-brain/web"]
