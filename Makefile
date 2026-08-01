.PHONY: test server-test web-install web-build web-test lint

test: server-test

server-test:
	cd server && PYTHONPATH=src python3 -m unittest discover -s tests -v

web-install:
	cd web && npm install

web-build:
	cd web && npm run build

web-test:
	cd web && npm run test

lint:
	cd server && python3 -m compileall -q src tests
	cd web && npm run typecheck
