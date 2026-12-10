# Airflow image with the libraries the pipeline needs, installed once at build time.
# Build:  docker compose build        Rebuild only when requirements-airflow.txt changes.
FROM apache/airflow:3.3.2

# Browsers are installed in a shared folder so the airflow user (any UID) can run them.
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers

COPY requirements-airflow.txt /requirements-airflow.txt
# Pinning apache-airflow here stops pip from upgrading/downgrading Airflow itself.
RUN pip install --no-cache-dir "apache-airflow==3.3.2" -r /requirements-airflow.txt

# Chromium + the system libraries it needs, for websites that require JavaScript or a login
# (source setting "render": "browser"). Needs root only for this step.
USER root
RUN /home/airflow/.local/bin/playwright install-deps chromium \
    && /home/airflow/.local/bin/playwright install chromium \
    && chmod -R a+rX /opt/pw-browsers \
    && rm -rf /var/lib/apt/lists/*
USER airflow
