FROM python:3.12-slim-trixie
RUN apt-get update && apt-get install -y --no-install-recommends rabbitmq-server redis-server && rm -rf /var/lib/apt/lists/*
RUN useradd -m -u 10001 tester && mkdir /lab && chown tester:tester /lab
USER tester
WORKDIR /lab
ENV PATH=/lab/env/bin:$PATH JASMIN_SRC=/lab/jasmin-0.11.1 ROOT_PATH=/lab/runtime
COPY --chown=tester:tester requirements.txt patch_*.py ./
RUN python -m venv env && env/bin/pip download --no-deps jasmin==0.11.1 && echo '6edd75f3570891e56b95bf6401790b6f7ee89a1c5ecd433da923871b7a5984c4  jasmin-0.11.1.tar.gz' | sha256sum -c - && tar xf jasmin-0.11.1.tar.gz && env/bin/pip install -r requirements.txt && env/bin/python patch_lab.py && env/bin/python patch_durable.py && env/bin/python patch_private.py && env/bin/python patch_phase4.py
COPY --chown=tester:tester *.py *.sh ./
CMD ["bash","run.sh"]
