#!/usr/bin/env bash
#
# Create the production server on Azure: resource group, firewall (NSG),
# static public IP and the VM itself. Run once, from a machine with `az login`
# done against the Azure for Students subscription.
#
#     deploy/azure/create-vm.sh            # SSH allowed from this machine's public IP
#     SSH_FROM=203.0.113.7 deploy/azure/create-vm.sh
#
# Safe to re-run: each step is "create or update". It never deletes anything;
# see deploy/azure/README.md for the teardown command.
#
# Firewall, inbound (Azure denies everything else by default):
#   22/tcp            from SSH_FROM only (your IP). Deploys are pull-based, so
#                     GitHub never needs SSH.
#   80/tcp            Caddy: Let's Encrypt challenge + redirect to HTTPS.
#   443/tcp, 443/udp  Caddy: HTTPS and HTTP/3.
#   32768-60999/udp   WebRTC audio for browser voice calls. aiortc binds a random
#                     port per call from Linux's ephemeral range and can't be
#                     narrowed. Only the AI service listens on UDP there.
set -euo pipefail

RG=${RG:-voiceops-rg}
LOCATION=${LOCATION:-indiasouthcentral}       # Hyderabad, allowed by the student policy
VM=${VM:-voiceops-vm}
SIZE=${SIZE:-Standard_B2als_v2}               # 2 vCPU (AMD), 4 GB
ADMIN=${ADMIN:-voiceops}
SSH_PUBKEY=${SSH_PUBKEY:-$HOME/.ssh/voiceops_azure.pub}
IMAGE=${IMAGE:-Canonical:ubuntu-24_04-lts:server:latest}
DISK_GB=${DISK_GB:-64}                        # images are built on the VM: room for build cache
TAGS="project=voiceops env=production"

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

command -v az >/dev/null || { echo "az not found: brew install azure-cli"; exit 1; }
[ -f "$SSH_PUBKEY" ] || { echo "no public key at $SSH_PUBKEY"; exit 1; }

SUB=$(az account show --query name -o tsv 2>/dev/null) || { echo "not logged in: run az login"; exit 1; }
case "$SUB" in
  *Student*) ;;
  *) echo "active subscription is '$SUB', expected Azure for Students."
     echo "pick it with: az account set --subscription 'Azure for Students'"; exit 1 ;;
esac

if [ -z "${SSH_FROM:-}" ]; then
  SSH_FROM=$(curl -fsS --max-time 10 https://api.ipify.org)
fi
[[ "$SSH_FROM" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "SSH_FROM '$SSH_FROM' is not an IPv4 address"; exit 1; }

say "Subscription: $SUB · $LOCATION · $SIZE · SSH from $SSH_FROM"

say "Resource group $RG"
az group create -n "$RG" -l "$LOCATION" --tags $TAGS -o none

say "Firewall (NSG) $VM-nsg"
az network nsg create -g "$RG" -n "$VM-nsg" -l "$LOCATION" --tags $TAGS -o none
rule() {  # name priority protocol ports source
  az network nsg rule create -g "$RG" --nsg-name "$VM-nsg" -n "$1" --priority "$2" \
    --direction Inbound --access Allow --protocol "$3" \
    --destination-port-ranges "$4" --source-address-prefixes "$5" -o none
}
rule ssh-from-admin 100 Tcp 22 "$SSH_FROM/32"
rule http           110 Tcp 80 '*'
rule https          120 '*' 443 '*'
rule webrtc-media   130 Udp 32768-60999 '*'

say "Static public IP $VM-ip"
az network public-ip create -g "$RG" -n "$VM-ip" -l "$LOCATION" --sku Standard \
  --allocation-method Static --version IPv4 --tags $TAGS -o none

if az vm show -g "$RG" -n "$VM" -o none 2>/dev/null; then
  say "VM $VM already exists, leaving it alone"
else
  say "VM $VM (takes a minute or two)"
  az vm create -g "$RG" -n "$VM" -l "$LOCATION" \
    --image "$IMAGE" --size "$SIZE" \
    --admin-username "$ADMIN" --ssh-key-values "$SSH_PUBKEY" --authentication-type ssh \
    --public-ip-address "$VM-ip" --nsg "$VM-nsg" \
    --os-disk-size-gb "$DISK_GB" --storage-sku StandardSSD_LRS \
    --tags $TAGS -o none
fi

say "Boot diagnostics (enables the serial console, the way back in if SSH breaks)"
az vm boot-diagnostics enable -g "$RG" -n "$VM" -o none

IP=$(az network public-ip show -g "$RG" -n "$VM-ip" --query ipAddress -o tsv)
say "Done"
cat <<EOF
  Public IP:  $IP
  SSH:        ssh -i ${SSH_PUBKEY%.pub} $ADMIN@$IP

  DNS at Name.com (voice-ops.live):
    A   @     $IP
    A   www   $IP
EOF
