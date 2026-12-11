FROM node:22-alpine

WORKDIR /app
COPY frontend/host-shell/package*.json ./
RUN npm ci
COPY frontend/host-shell/ ./
RUN npm run build

EXPOSE 5000
CMD ["npm", "run", "preview", "--", "--host", "0.0.0.0", "--port", "5000", "--strictPort"]
