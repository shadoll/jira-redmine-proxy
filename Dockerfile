FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOST=0.0.0.0
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
# A numeric UID lets Kubernetes check runAsNonRoot.
RUN pip install --no-cache-dir --root-user-action=ignore --disable-pip-version-check . \
    && groupadd --system --gid 10001 app \
    && useradd --system --no-create-home --uid 10001 --gid 10001 app
USER 10001:10001
EXPOSE 8099
CMD ["jira-redmine-proxy"]
