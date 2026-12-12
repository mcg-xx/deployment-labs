FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.txt && \
    python -c "from onelogin.saml2.auth import OneLogin_Saml2_Auth; import jwt, flask"
COPY . .
USER 65534:65534
ENTRYPOINT ["gunicorn", "--bind=0.0.0.0:8000", "--threads=4", "--workers=1", "--no-control-socket", "--worker-tmp-dir=/tmp"]
CMD ["app:app"]
