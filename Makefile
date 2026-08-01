.PHONY: test server-test web-install web-build web-test docs-install docs-build docs-serve setup-test setup-build lint

test: server-test

server-test:
	cd server && PYTHONPATH=src python3 -m unittest discover -s tests -v

web-install:
	cd web && npm install

web-build:
	cd web && npm run build

web-test:
	cd web && npm run test

docs-install:
	python3 -m pip install -r docs/requirements.txt

docs-build:
	mkdocs build --strict

docs-serve:
	mkdocs serve

setup-test:
	python3 -m unittest discover -s scripts/tests -v

setup-build:
	python3 scripts/build_setup_bundle.py --all --version 0.1.0-dev

lint:
	cd server && python3 -m compileall -q src tests
	cd web && npm run typecheck
	bash -n packaging/posix/dosehearth packaging/linux/postinstall.sh packaging/linux/preremove.sh packaging/linux/postremove.sh packaging/macos/postinstall
