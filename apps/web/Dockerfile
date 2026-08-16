FROM node:22-alpine AS dependencies
WORKDIR /workspace
COPY package.json ./
COPY package-lock.json ./
COPY apps/web/package.json apps/web/package.json
COPY apps/obsidian-plugin/package.json apps/obsidian-plugin/package.json
COPY packages/contracts/package.json packages/contracts/package.json
RUN npm ci

FROM dependencies AS builder
COPY apps/web apps/web
COPY packages/contracts packages/contracts
RUN npm run build --workspace @group-brain/web

FROM dependencies AS development
ENV NODE_ENV=development
COPY apps/web apps/web
COPY packages/contracts packages/contracts
USER node
EXPOSE 3000
CMD ["npm", "run", "dev", "--workspace", "@group-brain/web"]

FROM dependencies AS production-dependencies
RUN npm prune --omit=dev

FROM node:22-alpine AS runtime
ENV NODE_ENV=production
WORKDIR /workspace
COPY --from=production-dependencies --chown=node:node /workspace/node_modules node_modules
COPY --chown=node:node package.json ./
COPY --chown=node:node apps/web/package.json apps/web/package.json
COPY --chown=node:node packages/contracts/package.json packages/contracts/package.json
COPY --chown=node:node packages/contracts/src packages/contracts/src
COPY --from=builder --chown=node:node /workspace/apps/web/.next apps/web/.next
USER node
EXPOSE 3000
CMD ["npm", "run", "start", "--workspace", "@group-brain/web"]
