.PHONY: build up down logs ps run dry-run general test compose-check

build:
	docker compose --profile manual --profile test build

up:
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f radar-scheduler

ps:
	docker compose ps

run:
	docker compose --profile manual run --rm radar-once --verbose

dry-run:
	docker compose --profile manual run --rm radar-once --dry-run

general:
	docker compose --profile manual run --rm radar-once --general-only --verbose

test:
	docker compose --profile test run --rm radar-tests

compose-check:
	docker compose --profile manual --profile test config --quiet
