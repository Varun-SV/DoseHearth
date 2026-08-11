from pathlib import Path
import re

release = Path('.github/workflows/release.yml')
text = release.read_text(encoding='utf-8')
old = '          test -f /var/lib/dosehearth/release-lifecycle-probe\n'
new = '          sudo test -f /var/lib/dosehearth/release-lifecycle-probe\n'
if text.count(old) != 1:
    raise SystemExit('Expected exactly one unprivileged Linux retention assertion.')
release.write_text(text.replace(old, new), encoding='utf-8')

ci = Path('.github/workflows/ci.yml')
text = ci.read_text(encoding='utf-8')
replacement = '''  linux-installer-packaging:
    name: Linux installer lifecycle (${{ matrix.architecture }})
    strategy:
      fail-fast: false
      matrix:
        include:
          - os: ubuntu-24.04
            architecture: x64
          - os: ubuntu-24.04-arm
            architecture: arm64
    runs-on: ${{ matrix.os }}
    timeout-minutes: 45
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-python@v7
        with:
          python-version: "3.12"
          cache: pip
          cache-dependency-path: server/pyproject.toml
      - uses: actions/setup-node@v7
        with:
          node-version: "22"
          cache: npm
          cache-dependency-path: web/package-lock.json
      - name: Build embedded web administration interface
        working-directory: web
        run: |
          npm ci
          npm run build
      - name: Build the real native server runtime
        run: |
          python -m pip install -e "./server[packaging]"
          python scripts/release/build_native_runtime.py --output-dir dist/ci-runtime
          python scripts/release/smoke_native_runtime.py dist/ci-runtime/dosehearth-server
      - uses: actions/setup-go@v7
        with:
          go-version: "1.26.4"
          cache: false
      - name: Install the exact nFPM used by releases
        run: |
          go install github.com/goreleaser/nfpm/v2/cmd/nfpm@v2.47.0
          echo "$(go env GOPATH)/bin" >> "$GITHUB_PATH"
      - name: Build native Linux packages
        shell: bash
        run: |
          set -euo pipefail
          version=$(tr -d '\\r\\n' < VERSION)
          output="dist/ci-linux-${{ matrix.architecture }}"
          chmod 0755 packaging/native/dosehearth packaging/linux/*.sh scripts/release/*.sh
          scripts/release/build_linux_packages.sh \\
            "$version" "${{ matrix.architecture }}" dist/ci-runtime "$output"
          test "$(find "$output" -maxdepth 1 -name '*.deb' | wc -l)" -eq 1
          test "$(find "$output" -maxdepth 1 -name '*.rpm' | wc -l)" -eq 1
          test "$(find "$output" -maxdepth 1 -name '*.tar.gz' | wc -l)" -eq 1
      - name: Test install, restart, and data-retaining uninstall
        shell: bash
        run: |
          set -euo pipefail
          output="dist/ci-linux-${{ matrix.architecture }}"
          package=$(find "$output" -maxdepth 1 -name '*.deb' -print -quit)
          sudo dpkg --install "$package"
          curl --fail --retry 15 --retry-connrefused --retry-delay 2 \\
            http://127.0.0.1:8765/healthz
          sudo systemctl restart dosehearth.service
          curl --fail --retry 10 --retry-connrefused --retry-delay 2 \\
            http://127.0.0.1:8765/healthz
          sudo touch /var/lib/dosehearth/release-lifecycle-probe
          sudo dpkg --remove dosehearth-server
          sudo test -f /var/lib/dosehearth/release-lifecycle-probe
          if systemctl is-active --quiet dosehearth.service; then
            echo 'DoseHearth service remained active after package removal.' >&2
            exit 1
          fi

'''
pattern = r'  linux-installer-packaging:\n.*?(?=  windows-installer-packaging:\n)'
updated, count = re.subn(pattern, replacement, text, count=1, flags=re.S)
if count != 1:
    raise SystemExit('Could not replace the Linux installer CI job exactly once.')
ci.write_text(updated, encoding='utf-8')

changelog = Path('CHANGELOG.md')
text = changelog.read_text(encoding='utf-8')
marker = '## Unreleased\n'
entry = '''## Unreleased

## 0.1.3 - 2026-08-12

### Fixed

- Linux release lifecycle validation now checks retained private household data with the
  required privileges instead of treating the intended `0750` data-directory permissions as
  data loss.
- Pull requests now exercise the real Linux native runtime, DEB/RPM packaging, service start,
  restart, uninstall, and retained-data checks independently on x64 and ARM64 runners before
  a release version can reach `main`.
'''
if text.count(marker) != 1:
    raise SystemExit('Expected exactly one Unreleased changelog heading.')
changelog.write_text(text.replace(marker, entry, 1), encoding='utf-8')
