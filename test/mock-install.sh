#!/usr/bin/env bash
# Mock-Installer-Test wie MensaSpeiseplan: pct/pveam/pvesm/pvesh/curl faken,
# prüfen, dass der Outer-Installer die richtigen Befehle absetzt. Kein Proxmox.
set -Eeuo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
LOG="$TMP/pct.log"
mkdir -p "$TMP/bin" "$TMP/fakebin"

cat > "$TMP/bin/pct" <<EOF
#!/usr/bin/env bash
echo "pct \$*" >> "$LOG"
case "\$1" in
  list) echo " 250 immo-radar running" ;;
  config) echo "hostname: immo-radar" ;;
  exec) echo "mock-exec-ok" ;;
  status) echo "status: running" ;;
esac
exit 0
EOF

cat > "$TMP/bin/pveam" <<'EOF'
#!/usr/bin/env bash
case "$1" in
  list) echo "local:vztmpl/debian-12-standard_12.7-1_amd64.tar.zst" ;;
  available) echo "system debian-12-standard_12.7-1_amd64.tar.zst" ;;
  update|download) : ;;
esac
exit 0
EOF

printf '#!/usr/bin/env bash\necho "local-lvm active"\nexit 0\n' > "$TMP/bin/pvesm"
printf '#!/usr/bin/env bash\nif [ "$1 $2" = "get /cluster/nextid" ]; then echo 250; fi\nexit 0\n' > "$TMP/bin/pvesh"

# curl-Stub: URL-Downloads (Tarball) durch leeres Archiv ersetzen,
# Health-Checks (pct exec curl läuft eh über pct-Stub) einfach OK melden.
cat > "$TMP/bin/curl" <<'EOF'
#!/usr/bin/env bash
out=""
prev=""
for a in "$@"; do
  if [ "$prev" = "-o" ]; then out="$a"; fi
  prev="$a"
done
if [ -n "$out" ]; then
  tar -czf "$out" --files-from /dev/null
  exit 0
fi
exit 0
EOF

chmod +x "$TMP/bin/"*
export PATH="$TMP/bin:$PATH"

bash -n "$REPO/install/immo-radar.sh"
bash -n "$REPO/install/immo-radar-inner.sh"
echo "bash -n OK"

# Outer im Mock laufen lassen (bestehender CT 250 → Update-Pfad).
# Der Outer verlangt root (EUID=0) – lokal per fakeroot vortäuschen,
# auf dem Proxmox-Host läuft das Skript ohnehin als root.
RUNNER=()
if [ "$(id -u)" -ne 0 ] && command -v fakeroot >/dev/null 2>&1; then
  RUNNER=(fakeroot)
fi
"${RUNNER[@]}" bash "$REPO/install/immo-radar.sh" --port 8782 >"$TMP/out.log" 2>&1 \
  || { cat "$TMP/out.log"; echo "MOCK-INSTALL FEHLGESCHLAGEN"; exit 1; }

grep -q "pct push 250" "$LOG" || { echo "pct push fehlt"; cat "$LOG"; exit 1; }
grep -q "immo-radar-inner.sh" "$LOG" || { echo "Inner-Start fehlt"; cat "$LOG"; exit 1; }
grep -qE "pct start 250|--start 1" "$LOG" || { echo "Container-Start fehlt"; cat "$LOG"; exit 1; }
# Regressionen vom 14.12.2026: Template muss eine Datei sein (nicht "118.00MB"),
# und net0 muss ip= enthalten, sonst startet der CT ohne Netzwerk.
grep -q "debian-1[23]-standard[^ ]*_amd64.tar.zst" "$LOG" || { echo "Template-Datei fehlt im pct-Aufruf"; cat "$LOG"; exit 1; }
if grep -q "pct create" "$LOG" && ! grep "pct create" "$LOG" | grep -q "ip=dhcp"; then
  echo "net0 ohne ip=dhcp"; cat "$LOG"; exit 1
fi
echo "MOCK-INSTALL OK (pct-Aufrufe protokolliert)"
cat "$LOG"
