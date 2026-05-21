VENV := venv
PYTHON := $(VENV)/bin/python
PIP := $(VENV)/bin/pip

.PHONY: setup run serve clean

setup:
	python3 -m venv $(VENV)
	$(PIP) install -r requirements.txt

# CLI usage: make run BREAK="6x UMA draft, 2x CMM collector" MODE=digit
run:
	$(PYTHON) analyzer.py --mode $(MODE) "$(BREAK)"

# Start the web server locally
serve:
	$(VENV)/bin/uvicorn app:app --reload --port 8000

clean:
	rm -rf $(VENV)
