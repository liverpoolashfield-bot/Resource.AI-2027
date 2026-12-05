FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml ./
COPY resourceai ./resourceai
RUN pip install --no-cache-dir . && useradd --system --uid 10001 resourceai \
    && mkdir /state && chown 10001 /state
USER 10001
EXPOSE 8000 8765
HEALTHCHECK --interval=15s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health')"
CMD ["uvicorn", "--factory", "resourceai.api.app:create_app", "--host", "0.0.0.0", "--port", "8000"]
