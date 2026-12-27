FROM python:3.13-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd -m ops && mkdir data && chown ops data
# The code comes last, so a deploy with only code changes reuses every step above.
COPY workspaces ./workspaces
COPY app ./app
USER ops
# One worker only: the bots run inside this process.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
