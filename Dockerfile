FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TIKTOKEN_CACHE_DIR=/app/.tiktoken

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"

COPY kb ./kb
COPY main.py ask.py chat.py ./
COPY web ./web

RUN useradd --create-home app && chown -R app /app
USER app

# `docker run -e API_KEY=... <image>` and `docker run -e API_KEY=... <image> main.py` both work.
ENTRYPOINT ["python"]
CMD ["main.py"]
