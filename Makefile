
COMPOSE ?= docker compose -f compose.yaml

.PHONY: local

local:
	$(COMPOSE) up -d --build
