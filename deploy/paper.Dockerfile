FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml README.md alembic.ini ./
COPY apps ./apps
COPY packages ./packages
COPY migrations ./migrations
RUN pip install --no-cache-dir '.[agent,dev]'
CMD ["uvicorn", "praxis_evaluation.lab_service:app", "--host", "0.0.0.0", "--port", "8000"]
