.PHONY: run seed test e2e down

run:
	docker compose up --build

seed:
	docker compose run --build --rm backend python -m app.seed

test:
	docker compose run --build --rm backend pytest

e2e:
	npm run e2e

down:
	docker compose down
