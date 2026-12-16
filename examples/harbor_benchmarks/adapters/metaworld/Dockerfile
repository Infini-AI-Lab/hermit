FROM python:3.11-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglfw3 libegl1 libglib2.0-0 git ca-certificates
RUN pip install --no-cache-dir metaworld==3.1.2 gymnasium==1.4.0 numpy==2.4.6 packaging \
 && python -c "import shutil, metaworld; from pathlib import Path; shutil.rmtree(Path(metaworld.__file__).parent / 'policies')"
ENV OPENBLAS_NUM_THREADS=1
WORKDIR /app
RUN touch /app/policy.py
COPY sim.py env.txt /opt/
