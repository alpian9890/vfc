#!/bin/sh
# Runs inside a disposable native Ubuntu 24.04 container, without network.
set -eu
case "$(uname -m)" in aarch64|x86_64) ;; *) exit 1;; esac
! command -v python3
! command -v node
# A bind mount retains the host runner UID. A root self-install must use a
# root-owned copy, just as extracting the downloaded archive as root would.
cp /artifact/vie-${VIE_BUILD_ARCH:-arm64} /tmp/vie-${VIE_BUILD_ARCH:-arm64}
chmod 755 /tmp/vie-${VIE_BUILD_ARCH:-arm64}
case "$(/tmp/vie-${VIE_BUILD_ARCH:-arm64} --version)" in
    'vie '[0-9]*) ;;
    *) exit 1 ;;
esac
cd /tmp
/tmp/vie-${VIE_BUILD_ARCH:-arm64} login --help >/dev/null
/tmp/vie-${VIE_BUILD_ARCH:-arm64} install --prefix /opt/vie-test --no-env
if /opt/vie-test/bin/vie doctor --check-driver --json > /tmp/doctor.json; then
    :
else
    doctor_status=$?
    cat /tmp/doctor.json
    ldconfig -p
    exit "$doctor_status"
fi
# Require these successful checks; warning-only OS browser libraries are expected.
tr -d '\n ' < /tmp/doctor.json > /tmp/doctor-compact.json
grep -q '"name":"driver_runtime","capability":"login","status":"OK"' /tmp/doctor-compact.json
/opt/vie-test/bin/vie useragent set 'Vie-Minimal-CI/1'
/opt/vie-test/bin/vie useragent --json
/opt/vie-test/bin/vie useragent reset
/opt/vie-test/bin/vie env --json
/opt/vie-test/bin/vie uninstall --prefix /opt/vie-test --yes
test ! -e /opt/vie-test/bin/vie
echo 'PASS: Ubuntu minimal, offline SDK/Node driver and self-install without system Python/Node'
