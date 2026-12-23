.PHONY: up down logs lint test test-stack

up:            ## Build and start everything
	docker compose up --build --wait

down:          ## Stop everything; data is kept
	docker compose down

logs:
	docker compose logs -f gateway control-plane

lint:
	docker compose --profile test build -q tests
	docker compose run --rm --no-deps tests sh -c "ruff check . && ruff format --check ."

test:          ## Unit tests
	docker compose --profile test build -q tests
	docker compose run --rm --no-deps tests pytest -q

test-stack: up ## Contract tests against the running stack
	docker compose --profile test build -q tests
	docker compose run --rm tests
