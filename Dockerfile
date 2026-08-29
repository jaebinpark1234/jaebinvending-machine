FROM python:3.12-slim

WORKDIR /app
COPY . .

ENV RUN_MODE=web
ENV STORE_MODE=preview
ENV PORT=3000

EXPOSE 3000
CMD ["python", "-u", "app.py"]
