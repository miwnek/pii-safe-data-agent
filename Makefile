# Shortcuts for the common commands. Each target is one line, so you can also run it by hand.
.PHONY: install test lint data views gold eval web docker-build docker-run

ADC := $(HOME)/.config/gcloud/application_default_credentials.json

install:  ## install pinned dependencies (uv.lock)
	uv sync

test:  ## unit tests, no network
	uv run pytest -q

lint:
	uv run ruff check .

data:  ## generate the synthetic data and load it into the `raw` dataset
	uv run python -m pii_agent.load_raw

views:  ## create the de-identified views in the `safe` dataset
	uv run python -m pii_agent.create_views

gold:  ## run all gold SQL and print a review sheet
	uv run python eval/check_gold.py

eval:  ## scored eval on the test set (cached and resumable)
	uv run python eval/run_eval.py

web:  ## chat UI with both agent variants
	uv run adk web apps

docker-build:
	docker build -t pii-safe-data-agent .

# Credentials stay outside the image: .env is passed at run time and the gcloud
# application-default credentials file is mounted read-only.
docker-run:
	docker run --rm -p 127.0.0.1:8000:8000 --env-file .env \
		-v $(ADC):/secrets/adc.json:ro -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/adc.json \
		pii-safe-data-agent
