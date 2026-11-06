#!/bin/bash
# Create a VirtualBox test machine that boots a FallbackImager image.
# Usage: ./run-vm.sh IMAGE [EXTRA_DISK|SIZE]
#   IMAGE       raw boot image from make-fbimage (required)
#   EXTRA_DISK  optional second disk to acquire (raw image), or a size
#               such as 2G / 2048 (MiB). Default: empty 2G disk.

set -euo pipefail

VM_NAME="Fallbackup"
VM_DIR="$HOME/VirtualBox VMs/$VM_NAME"
BOOT_VDI="$VM_DIR/boot_disk.vdi"
TEST_VDI="$VM_DIR/test_disk.vdi"
DEFAULT_TEST_MB=2048

usage() {
	echo "Usage: $0 IMAGE [EXTRA_DISK|SIZE]" >&2
	echo "  IMAGE        raw FallbackImager boot image (make-fbimage -i)" >&2
	echo "  EXTRA_DISK   optional second disk image to attach" >&2
	echo "  SIZE         optional blank test disk, e.g. 2G or 2048 (MiB)" >&2
	echo "               default if omitted: empty 2G disk" >&2
	exit 1
}

size_to_mb() {
	local raw="${1^^}"
	raw="${raw%IB}"
	case "$raw" in
		*[0-9]G) echo $(( ${raw%G} * 1024 )) ;;
		*[0-9]M) echo "${raw%M}" ;;
		*[0-9]T) echo $(( ${raw%T} * 1024 * 1024 )) ;;
		*[0-9])  echo "$raw" ;;
		*)
			echo "Not a disk size: $1" >&2
			exit 1
			;;
	esac
}

if [[ $# -lt 1 || "$1" == "-h" || "$1" == "--help" ]]; then
	usage
fi

IMAGE=$(readlink -f -- "$1")
if [[ ! -e "$IMAGE" ]]; then
	echo "Image not found: $1" >&2
	exit 1
fi
EXTRA="${2-}"

VBOX=$(command -v VBoxManage || command -v vboxmanage || true)
if [[ -z "$VBOX" ]]; then
	echo "VBoxManage not found (install VirtualBox)" >&2
	exit 1
fi

if "$VBOX" list runningvms | grep -q "\"$VM_NAME\""; then
	"$VBOX" controlvm "$VM_NAME" poweroff || true
	sleep 2
fi
if "$VBOX" list vms | grep -q "\"$VM_NAME\""; then
	"$VBOX" unregistervm "$VM_NAME" --delete
fi

mkdir -p "$VM_DIR"
rm -f "$BOOT_VDI" "$TEST_VDI"

"$VBOX" createvm --name "$VM_NAME" --ostype "Debian_64" --register --basefolder "$HOME/VirtualBox VMs"
"$VBOX" modifyvm "$VM_NAME" \
	--memory 2048 \
	--vram 128 \
	--cpus 2 \
	--firmware efi \
	--ioapic on \
	--boot1 disk \
	--boot2 none \
	--boot3 none \
	--boot4 none \
	--nic1 nat \
	--mouse usbtablet
"$VBOX" storagectl "$VM_NAME" --name "SATA Controller" --add sata --controller IntelAhci --portcount 4 --bootable on

"$VBOX" convertfromraw "$IMAGE" "$BOOT_VDI" --format VDI
"$VBOX" storageattach "$VM_NAME" --storagectl "SATA Controller" --port 0 --device 0 --type hdd --medium "$BOOT_VDI"

if [[ -n "$EXTRA" && -e "$EXTRA" ]]; then
	EXTRA_ABS=$(readlink -f -- "$EXTRA")
	"$VBOX" convertfromraw "$EXTRA_ABS" "$TEST_VDI" --format VDI
else
	MB="$DEFAULT_TEST_MB"
	if [[ -n "$EXTRA" ]]; then
		MB=$(size_to_mb "$EXTRA")
	fi
	"$VBOX" createmedium disk --filename "$TEST_VDI" --size "$MB" --format VDI
fi
"$VBOX" storageattach "$VM_NAME" --storagectl "SATA Controller" --port 1 --device 0 --type hdd --medium "$TEST_VDI"

"$VBOX" startvm "$VM_NAME" --type gui
echo "Started $VM_NAME (boot: $IMAGE, test disk: $TEST_VDI)"
