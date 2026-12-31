FROM python:3.12-slim-trixie AS common
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-17 postgresql-client-17 util-linux ca-certificates && rm -rf /var/lib/apt/lists/* && useradd --create-home --uid 10001 pilot
WORKDIR /app
ENV PATH=/app/env/bin:/usr/lib/postgresql/17/bin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY core/requirements.txt core/requirements.txt
COPY portal/requirements.txt portal/requirements.txt
RUN python -m venv env
FROM common AS web
RUN apt-get update && apt-get install -y --no-install-recommends nginx age && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir -r portal/requirements.txt gunicorn==23.0.0
COPY core core
COPY portal portal
COPY ops ops
ENV XDG_STATE_HOME=/data LABPG=/data/jampa/portal JAMPA_CONTAINER=yes
RUN chmod -R a+rX /app
USER 10001:10001
CMD ["bash","portal/start.sh","pilot"]
FROM common AS gateway
RUN apt-get update && apt-get install -y --no-install-recommends rabbitmq-server redis-server && rm -rf /var/lib/apt/lists/*
ENV JASMIN_SRC=/app/jasmin-0.11.1 PATH=/app/env/bin:/usr/lib/postgresql/17/bin:/usr/lib/rabbitmq/bin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
COPY requirements.txt patch_*.py ./
RUN pip download --no-deps jasmin==0.11.1 && echo '6edd75f3570891e56b95bf6401790b6f7ee89a1c5ecd433da923871b7a5984c4  jasmin-0.11.1.tar.gz' | sha256sum -c - && tar xf jasmin-0.11.1.tar.gz && pip install --no-cache-dir -r requirements.txt -r core/requirements.txt && python patch_lab.py && python patch_durable.py && python patch_private.py && python patch_phase4.py
COPY core core
COPY ops ops
COPY *.py *.sh ./
RUN chmod -R a+rX /app
USER 10001:10001
CMD ["bash","ops/gateway.sh"]
