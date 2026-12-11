FROM node:22-alpine

WORKDIR /app
COPY frontend/mfe-tickets/package*.json ./
RUN npm ci
COPY frontend/mfe-tickets/ ./
RUN npm run build

EXPOSE 5002
CMD ["npm", "run", "preview", "--", "--host", "0.0.0.0", "--port", "5002", "--strictPort"]
