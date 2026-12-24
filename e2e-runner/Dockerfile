FROM mcr.microsoft.com/playwright:v1.66.1-noble@sha256:6e51ecafc37cbc4a35e851b5610767561f89e7f0de7d2e91032b74a24f854199 AS ubuntu-packages
ARG OS_PATCH_DAY=unset
ARG UBUNTU_ARCHIVE_HOST=archive.ubuntu.com
# The hosted build must receive complete signed indexes, including security updates.
#
# From v1.66.0 the Playwright image unpacks Node from the nodejs.org archive into
# /usr/local. Up to v1.65.2 it installed the NodeSource apt package, which this
# stage upgraded. The patched Node (CVE-2026-143945) is therefore the same archive
# one patch release later, checked against the SHA-256 that
# https://nodejs.org/dist/v26.15.1/SHASUMS256.txt lists for it. python3 arrived
# with the NodeSource package, so it is installed here now.
RUN sed -i -e "s|http://azure.archive.ubuntu.com/ubuntu|https://${UBUNTU_ARCHIVE_HOST}/ubuntu|g" \
           -e "s|http://security.ubuntu.com/ubuntu|https://${UBUNTU_ARCHIVE_HOST}/ubuntu|g" \
           /etc/apt/sources.list.d/ubuntu.sources \
    && apt-get -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -o Acquire::Retries=3 --no-install-recommends -y python3 \
    && case "$(dpkg --print-architecture)" in \
        amd64) node_arch=x64 node_sha256=1866b4e5a0116e006cdffd40c32980429760613406df18fa5e8900efd0a662cd ;; \
        arm64) node_arch=arm64 node_sha256=445cbe20f8dd106dabd470c81bcb0f7758684dac81dc2b68dffcb8af6de927b5 ;; \
        *) echo "no pinned Node archive for $(dpkg --print-architecture)" >&2; exit 1 ;; \
    esac \
    && curl --fail --silent --show-error --location --retry 3 \
        "https://nodejs.org/dist/v26.15.1/node-v26.15.1-linux-${node_arch}.tar.gz" -o /tmp/node.tar.gz \
    && echo "${node_sha256}  /tmp/node.tar.gz" | sha256sum -c - \
    && rm -rf /usr/local/lib/node_modules/npm /usr/local/include/node \
    && tar -xzf /tmp/node.tar.gz -C /usr/local --strip-components=1 --no-same-owner --exclude='*.md' --exclude=LICENSE \
    && rm /tmp/node.tar.gz \
    && test "$(command -v node)" = /usr/local/bin/node && test "$(node --version)" = v26.15.1

FROM ubuntu-packages AS reporter-build
WORKDIR /release
ENV CYPRESS_CACHE_FOLDER=/opt/cypress PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
# Noble ships Maven 3.8.7; Surefire 3.7.0 and later require Maven 3.9+.
# Use the upstream checksum-verified Maven 3.9 distribution only in this build stage.
RUN apt-get install -o Acquire::Retries=3 --no-install-recommends -y openjdk-17-jdk-headless golang-go curl \
    && curl --fail --silent --show-error --location --retry 3 \
        https://repo.maven.apache.org/maven2/org/apache/maven/apache-maven/3.9.16/apache-maven-3.9.16-bin.tar.gz \
        -o /tmp/apache-maven.tar.gz \
    && echo "831a8591fe20c8243b1dbe7d71e3244f31d1665b0804b2e825e38cbbe5ce0cafb8338851f90780735568773e0a6cd07bbec107cda0b896b008b861075358b6f6  /tmp/apache-maven.tar.gz" | sha512sum -c - \
    && tar -xzf /tmp/apache-maven.tar.gz -C /opt \
    && rm /tmp/apache-maven.tar.gz
ENV PATH="/opt/apache-maven-3.9.16/bin:$PATH"
RUN mvn --version | grep -F "Apache Maven 3.9.16"
COPY client/js ./client/js
COPY e2e-runner/reporters/prepare.py ./e2e-runner/reporters/
COPY e2e-runner/reporters/js/package*.json ./e2e-runner/reporters/js/
RUN python3 e2e-runner/reporters/prepare.py javascript
COPY client/go ./client/go
COPY e2e-runner/reporters/go ./e2e-runner/reporters/go
# The reporter embeds its compiler's standard library in the runtime binary.
RUN GOTOOLCHAIN=go1.27.5 python3 e2e-runner/reporters/prepare.py go
COPY client/java ./client/java
COPY e2e-runner/reporters/java ./e2e-runner/reporters/java
RUN python3 e2e-runner/reporters/prepare.py java

FROM ubuntu-packages
WORKDIR /release
RUN test "$(node --version)" = v26.15.1 && test "$(python3 --version)" = "Python 3.12.3" \
    && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=3 upgrade -y \
    && apt-get install -o Acquire::Retries=3 --no-install-recommends -y python3-venv openjdk-17-jre-headless xvfb xauth libgtk-3-0 libnotify4 libxtst6 \
    && rm -rf /var/lib/apt/lists/* && python3 -m venv /opt/release-venv
ENV PATH="/opt/release-venv/bin:$PATH" PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
ENV CYPRESS_CACHE_FOLDER=/opt/cypress
COPY --from=reporter-build /opt/cypress /opt/cypress
COPY --from=reporter-build /release/client/js/package.json ./client/js/package.json
COPY --from=reporter-build /release/client/js/dist ./client/js/dist
COPY --from=reporter-build /release/e2e-runner/reporters/js/node_modules ./e2e-runner/reporters/js/node_modules
COPY --from=reporter-build /release/e2e-runner/reporters/prepared ./e2e-runner/reporters/prepared
COPY frontend/package.json frontend/package-lock.json ./frontend/
# The suite invokes the locked Playwright CLI with node. npm is build-only.
RUN cd frontend && npm ci --no-audit --no-fund && npm cache clean --force \
    && rm -rf /usr/local/lib/node_modules/npm && rm -f /usr/local/bin/npm /usr/local/bin/npx \
    && hash -r && ! command -v npm && ! command -v npx
COPY cli ./cli
COPY mcp ./mcp
COPY e2e-runner/requirements-lock.txt ./e2e-runner/
# Hashed lock (`make lock-python`, from e2e-runner/requirements.txt,
# mcp/requirements.txt and cli/pyproject.toml); the CLI goes in as its own
# wheel with --no-deps, and `pip check` fails the build if it needs a package
# the lock does not hold. The wheel is built in a throwaway virtual environment
# with the hashed build lock (hatchling) and --no-build-isolation, so pip does
# not download the newest build backend, and none of it stays in the image.
COPY scripts/requirements-build.txt ./scripts/
RUN pip install --no-cache-dir --require-hashes -r e2e-runner/requirements-lock.txt \
    && python3 -m venv /tmp/wheel-build \
    && /tmp/wheel-build/bin/pip install --no-cache-dir --require-hashes -r scripts/requirements-build.txt \
    && /tmp/wheel-build/bin/pip wheel --no-cache-dir --no-build-isolation --no-deps --wheel-dir /tmp/cli-wheel ./cli \
    && pip install --no-cache-dir --no-deps /tmp/cli-wheel/*.whl \
    && rm -rf /tmp/cli-wheel /tmp/wheel-build && pip check
COPY e2e-runner ./e2e-runner
COPY samples ./samples
COPY client/*.py ./client/
COPY scripts/release/release_manifest.py ./scripts/release/
COPY scripts/release/factory_scenarios.py scripts/release/factory_shadow.py ./scripts/release/
COPY frontend/playwright.release.config.ts ./frontend/
COPY frontend/tests/release ./frontend/tests/release/
# Source modules the release specs import (security-controls.spec.ts). Missing,
# Playwright stops loading the suite and every browser journey reads BLOCKED
# (0.1.1 campaign run 46304826448). test_release_image_copies_spec_imports.py
# fails when a spec imports a file this image does not copy.
COPY frontend/src/test/security-response-policy.ts ./frontend/src/test/
ENTRYPOINT ["python", "e2e-runner/run.py"]
