#!/usr/bin/env bash
# ==============================================================================
# TARDIS · Extensión Soberana Nodo Beta (omarchy-2.local / Apple iMac 14,1)
# ==============================================================================
# Ejecuta en una sola corrida autónoma en omarchy-2.local:
#   1. Actualización integral Arch Linux + Omarchy + limpieza de cachés/logs
#   2. Sintonización Ring-0 de kernel (VM, BBR, inotify, fstrim, zram)
#   3. Habilitación SSH (con llave pública de omarchy.local) + firewall LAN-only
#   4. Instalación y sintonización de Ollama (0.0.0.0:11434) + modelos satelitales
#   5. Instalación de tardis-node-beta.service (:8757) + almacenamiento compartido NFS
# ==============================================================================
set -euo pipefail

PRIMARY_HOST="${TARDIS_PRIMARY_HOST:-REDACTED_IP}"
PRIMARY_PORT="${TARDIS_PRIMARY_PORT:-8757}"
PRIMARY_BASE="http://${PRIMARY_HOST}:${PRIMARY_PORT}"
TARGET_USER="${USER:-m11}"
TARGET_HOME="$(eval echo "~${TARGET_USER}")"
PUBKEY="__TARDIS_ALPHA_SSH_PUBKEY__"

echo "╔══════════════════════════════════════════════════════════════════════╗"
echo "║  ⚡ TARDIS NODE BETA PROVISIONER · omarchy-2.local -> Clúster LAN    ║"
echo "╚══════════════════════════════════════════════════════════════════════╝"

echo "[1/8] Actualizando sistema base Arch Linux + paquetes esenciales..."
sudo pacman -Syu --noconfirm
sudo pacman -S --needed --noconfirm openssh pacman-contrib ollama nfs-utils python curl htop

if command -v omarchy-update >/dev/null 2>&1; then
  echo "[1b/8] Ejecutando omarchy-update..."
  omarchy-update || true
fi

echo "[2/8] Sintonizando kernel (memoria virtual, red BBR, I/O, descriptores)..."
sudo tee /etc/sysctl.d/99-omarchy-tardis-node.conf >/dev/null <<'EOF'
# TARDIS Node Beta (omarchy-2.local) — Eficiencia de Kernel y Red LAN Gigabit
vm.swappiness=15
vm.vfs_cache_pressure=50
vm.dirty_background_ratio=5
vm.dirty_ratio=15
vm.min_free_kbytes=65536
net.core.default_qdisc=fq
net.ipv4.tcp_congestion_control=bbr
net.core.rmem_max=16777216
net.core.wmem_max=16777216
fs.inotify.max_user_watches=524288
fs.file-max=524288
EOF
sudo sysctl --system >/dev/null || true

# Limitar crecimiento de logs systemd-journald para proteger disco y RAM
sudo mkdir -p /etc/systemd/journald.conf.d
sudo tee /etc/systemd/journald.conf.d/90-tardis-efficiency.conf >/dev/null <<'EOF'
[Journal]
SystemMaxUse=150M
RuntimeMaxUse=64M
MaxRetentionSec=14day
EOF
sudo systemctl restart systemd-journald || true
sudo journalctl --vacuum-size=150M >/dev/null 2>&1 || true
sudo paccache -rk2 >/dev/null 2>&1 || true
sudo systemctl enable --now fstrim.timer >/dev/null 2>&1 || true

# Perfil energético balanceado/eficiente
if command -v powerprofilesctl >/dev/null 2>&1; then
  powerprofilesctl set balanced 2>/dev/null || true
fi

echo "[3/8] Configurando SSH con llave pública del Nodo Alfa (${PRIMARY_HOST})..."
mkdir -p "${TARGET_HOME}/.ssh"
chmod 700 "${TARGET_HOME}/.ssh"
touch "${TARGET_HOME}/.ssh/authorized_keys"
chmod 600 "${TARGET_HOME}/.ssh/authorized_keys"
if [[ -n "${PUBKEY}" && "${PUBKEY}" != "__TARDIS_ALPHA_SSH_PUBKEY__" ]]; then
  grep -qxF "${PUBKEY}" "${TARGET_HOME}/.ssh/authorized_keys" || echo "${PUBKEY}" >> "${TARGET_HOME}/.ssh/authorized_keys"
fi
sudo systemctl enable --now sshd

echo "[4/8] Configurando Ollama Satélite en 0.0.0.0:11434 (optimizado para 8 GB Haswell AVX2)..."
sudo mkdir -p /etc/systemd/system/ollama.service.d
sudo tee /etc/systemd/system/ollama.service.d/90-tardis-mesh.conf >/dev/null <<'EOF'
[Service]
Environment="OLLAMA_HOST=0.0.0.0:11434"
Environment="OLLAMA_KEEP_ALIVE=15m"
Environment="OLLAMA_KV_CACHE_TYPE=q4_0"
Environment="OLLAMA_FLASH_ATTENTION=1"
Environment="OLLAMA_NUM_PARALLEL=2"
Environment="OLLAMA_MAX_LOADED_MODELS=2"
Environment="OMP_NUM_THREADS=4"
Environment="GGML_NUM_THREADS=4"
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now ollama.service

# Descargar modelos ligeros ideales para offloading de crítica TTC, RAG y tareas asíncronas
sleep 2
for mdl in deepseek-r1:1.5b qwen2.5:1.5b all-minilm:latest; do
  echo "  -> Verificando modelo satélite: ${mdl}..."
  ollama pull "${mdl}" || true
done

echo "[5/8] Preparando almacenamiento compartido NFS (/opt/imac-cluster-storage)..."
sudo mkdir -p /opt/imac-cluster-storage/_cluster_jobs /opt/imac-cluster-storage/tardis_vault_replica /opt/imac-cluster-storage/failover_state
sudo chown -R "${TARGET_USER}:${TARGET_USER}" /opt/imac-cluster-storage
if ! grep -q "^/opt/imac-cluster-storage " /etc/exports 2>/dev/null; then
  echo "/opt/imac-cluster-storage REDACTED_IP(rw,sync,no_subtree_check) REDACTED_IP(rw,sync,no_subtree_check)" | sudo tee -a /etc/exports >/dev/null
fi
sudo exportfs -ra 2>/dev/null || true
sudo systemctl enable --now nfs-server.service 2>/dev/null || true

echo "[6/8] Instalando Daemon Satélite TARDIS Node Beta (:8757)..."
mkdir -p "${TARGET_HOME}/.local/bin" "${TARGET_HOME}/.config/systemd/user"
curl -fsSL "${PRIMARY_BASE}/api/mesh/node_beta_daemon.py" -o "${TARGET_HOME}/.local/bin/tardis-node-beta-daemon.py"
chmod +x "${TARGET_HOME}/.local/bin/tardis-node-beta-daemon.py"

cat > "${TARGET_HOME}/.config/systemd/user/tardis-node-beta.service" <<EOF
[Unit]
Description=TARDIS Node Beta Satellite Daemon (omarchy-2.local :8757)
After=network-online.target ollama.service

[Service]
Type=simple
ExecStart=/usr/bin/python3 ${TARGET_HOME}/.local/bin/tardis-node-beta-daemon.py
Environment=TARDIS_PRIMARY_HUB=http://${PRIMARY_HOST}:8758
Environment=NODE_BETA_PORT=8757
Environment=NODE_BETA_STORAGE=/opt/imac-cluster-storage
Restart=always
RestartSec=3
Nice=5

[Install]
WantedBy=default.target
EOF

sudo loginctl enable-linger "${TARGET_USER}" 2>/dev/null || true
systemctl --user daemon-reload
systemctl --user enable --now tardis-node-beta.service

echo "[7/8] Aplicando reglas firewall UFW estrictamente para la red LAN REDACTED_IP/24..."
if command -v ufw >/dev/null 2>&1; then
  sudo ufw allow from REDACTED_IP/24 to any port 22 proto tcp comment "TARDIS LAN SSH"
  sudo ufw allow from REDACTED_IP/24 to any port 8757 proto tcp comment "TARDIS Node Beta Daemon"
  sudo ufw allow from REDACTED_IP/24 to any port 8758 proto tcp comment "TARDIS Failover Sentinel"
  sudo ufw allow from REDACTED_IP/24 to any port 11434 proto tcp comment "TARDIS Ollama Mesh"
  sudo ufw allow from REDACTED_IP/24 to any port 2049 proto tcp comment "TARDIS NFS Fabric"
fi

echo "[8/8] Activando micrófono, cámara y servidor web TARDIS en vivo en esta Mac..."
# Asegurar micrófono desmuteado al 100% en PipeWire
if command -v pactl >/dev/null 2>&1; then
  pactl set-source-mute @DEFAULT_SOURCE@ 0 2>/dev/null || true
  pactl set-source-volume @DEFAULT_SOURCE@ 100% 2>/dev/null || true
fi

# Habilitar origen LAN seguro en Chromium para cámara + micrófono sobre http://REDACTED_IP:8757
mkdir -p "${TARGET_HOME}/.config"
FLAGS_FILE="${TARGET_HOME}/.config/chromium-flags.conf"
touch "${FLAGS_FILE}"
ORIGIN_FLAG="--unsafely-treat-insecure-origin-as-secure=${PRIMARY_BASE}"
grep -qxF "${ORIGIN_FLAG}" "${FLAGS_FILE}" || echo "${ORIGIN_FLAG}" >> "${FLAGS_FILE}"

# Crear acceso directo en lanzador Omarchy para TARDIS Live
mkdir -p "${TARGET_HOME}/.local/share/applications"
cat > "${TARGET_HOME}/.local/share/applications/tardis-live.desktop" <<EOF
[Desktop Entry]
Name=TARDIS Live (Voz y Cámara)
Comment=Extensión soberana de TARDIS en red local con conversación en vivo
Exec=/usr/bin/chromium --new-window --autoplay-policy=no-user-gesture-required --unsafely-treat-insecure-origin-as-secure=${PRIMARY_BASE} ${PRIMARY_BASE}/?autolive=1
Icon=camera-web
Terminal=false
Type=Application
Categories=Network;AudioVideo;
EOF

# Abrir TARDIS Web UI en el escritorio Wayland de la Mac (desacoplado de la TTY)
if [ -x /usr/bin/chromium ] || command -v chromium >/dev/null 2>&1; then
  BROWSER_BIN="$(command -v /usr/bin/chromium || command -v chromium)"
  W_DISP="${WAYLAND_DISPLAY:-wayland-1}"
  X_RUN="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
  if [ -S "${X_RUN}/${W_DISP}" ] || [ -n "${DISPLAY:-}" ]; then
    WAYLAND_DISPLAY="${W_DISP}" XDG_RUNTIME_DIR="${X_RUN}" \
      nohup "${BROWSER_BIN}" --new-window \
      --autoplay-policy=no-user-gesture-required \
      --unsafely-treat-insecure-origin-as-secure="${PRIMARY_BASE}" \
      "${PRIMARY_BASE}/?autolive=1" </dev/null >/dev/null 2>&1 & disown || true
    echo "  -> Chromium abierto en ${PRIMARY_BASE}/?autolive=1 (conversación + cámara + micrófono)"
  else
    echo "  -> Sin sesión gráfica Wayland/X11 en esta terminal; usa el icono 'TARDIS Live' en el lanzador."
  fi
fi

echo ""
echo "════════════════════════════════════════════════════════════════════════"
echo "✅ NODO BETA (omarchy-2.local) ACTUALIZADO, OPTIMIZADO Y ENLAZADO A TARDIS"
echo "════════════════════════════════════════════════════════════════════════"
curl -sS http://127.0.0.1:8757/api/status || true
echo ""
