FROM node:22-alpine

WORKDIR /app
COPY frontend/mfe-events/package*.json ./
RUN npm ci
COPY frontend/mfe-events/ ./
RUN npm run build

EXPOSE 5001
CMD ["npm", "run", "preview", "--", "--host", "0.0.0.0", "--port", "5001", "--strictPort"]
