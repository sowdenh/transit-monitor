# One image runs every part of the monitor. Compose and Kubernetes pick the command.
FROM python:3.13-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

# Packages change less often than code, so installing them first keeps rebuilds quick.
COPY requirements.txt requirements-cloud.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-cloud.txt

COPY transit_monitor ./transit_monitor

# Run as an ordinary user, so a break-in does not start with root access.
USER 10001
CMD ["python", "-m", "transit_monitor.api"]
