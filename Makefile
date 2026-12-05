# Argus. One command:  make run
# POSIX make only (works with GNU make and BusyBox make). Platform-specific
# logic lives in run.py, which uses only the Python standard library.
# On systems where Python 3 is called `python`, use:  make run PY=python

PY = python3

.PHONY: run app docker-app all install test test-fast lint bench latency sensitivity mutate docker-build docker-run clean

run:
	$(PY) run.py run

app:
	$(PY) run.py app

all: run test

install:
	$(PY) run.py install

test:
	$(PY) run.py test

test-fast:
	$(PY) run.py test-fast

lint:
	$(PY) run.py argus lint

bench:
	$(PY) run.py bench

latency:
	$(PY) run.py latency

sensitivity:
	$(PY) run.py sensitivity

mutate:
	$(PY) run.py mutate

docker-build:
	docker build -t argus:1.0.0 .

docker-run: docker-build
	docker run --rm argus:1.0.0

docker-app: docker-build
	docker run --rm -p 8000:8000 argus:1.0.0 python -m argus serve --host 0.0.0.0 --port 8000

clean:
	$(PY) -c "import shutil; [shutil.rmtree(p, ignore_errors=True) for p in ('out', '.mutants')]"
