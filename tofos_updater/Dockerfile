FROM python:3.14-alpine
RUN apk add --no-cache ca-certificates
WORKDIR /app
COPY updater/ /app/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
CMD ["python", "-m", "server"]
