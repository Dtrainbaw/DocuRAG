ARG BASE=python:3.12-slim
FROM ${BASE}
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home rag && mkdir state && chown rag state
COPY app app
USER rag
EXPOSE 8000
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000","--workers","1"]

