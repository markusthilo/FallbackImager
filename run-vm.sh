#!/bin/bash
# Create a VirtualBox test machine that boots a FallbackImager image.
# Usage: ./run-vm.sh IMAGE
#
# test/testsource.vdi  empty 2GiB disk attached at start (acquire source)
# test/testbackup.raw  rebuilt on start (2GiB MBR + NTFS "testbackup"),
#                      hot-plugged after Enter; Esc skips attach and waits
# The raw IMAGE is used in place (VMDK wrapper, no VDI conversion).
# Stays running until the VM is shut down, then unregisters it and
# closes every attached medium.

set -euo pipefail

ROOT=$(cd "$(dirname "$0")" && pwd)
TEST_DIR="$ROOT/test"
VM_NAME="Fallbackup"
VM_DIR="$HOME/VirtualBox VMs/$VM_NAME"
BOOT_VMDK="$VM_DIR/boot_disk.vmdk"
BACKUP_VMDK="$TEST_DIR/testbackup.vmdk"
SOURCE_VDI="$TEST_DIR/testsource.vdi"
HOTPLUG_VDI="$TEST_DIR/hotplug-placeholder.vdi"
BACKUP_RAW="$TEST_DIR/testbackup.raw"
SIZE_2GIB=$((2 * 1024 * 1024 * 1024))

usage() {
	echo "Usage: $0 IMAGE" >&2
	echo "  IMAGE   raw FallbackImager boot image (make-fbimage.py -i)" >&2
	echo "Starts Fallbackup with IMAGE + test/testsource.vdi." >&2
	echo "Rebuilds test/testbackup.raw. Enter hot-plugs it; Esc skips attach." >&2
	echo "Waits until the VM is shut down, then deletes it from VirtualBox." >&2
	exit 1
}

# 2GiB sparse raw disk: DOS table, one NTFS partition labeled testbackup.
build_testbackup() {
	local loop part mkfs i
	mkfs=$(command -v mkfs.ntfs || command -v mkntfs || true)
	if [[ -z "$mkfs" ]]; then
		echo "mkfs.ntfs not found (install ntfs-3g)" >&2
		exit 1
	fi
	if ! command -v parted >/dev/null; then
		echo "parted not found" >&2
		exit 1
	fi
	echo "Building $BACKUP_RAW (2GiB MBR + NTFS testbackup)"
	rm -f "$BACKUP_RAW"
	truncate -s "$SIZE_2GIB" "$BACKUP_RAW"
	parted --script --align optimal "$BACKUP_RAW" mklabel msdos
	parted --script --align optimal "$BACKUP_RAW" mkpart primary ntfs 1MiB 100%
	loop=$(losetup --find --show --partscan "$BACKUP_RAW" 2>/dev/null || \
		sudo losetup --find --show --partscan "$BACKUP_RAW")
	part="${loop}p1"
	for i in $(seq 1 50); do
		[[ -b "$part" ]] && break
		sleep 0.1
	done
	if [[ ! -b "$part" ]]; then
		echo "Partition node $part not found after losetup $loop" >&2
		losetup -d "$loop" 2>/dev/null || sudo losetup -d "$loop"
		exit 1
	fi
	if ! "$mkfs" -Q -F -L testbackup -p 2048 -H 255 -S 63 "$part" >/dev/null 2>&1; then
		sudo "$mkfs" -Q -F -L testbackup -p 2048 -H 255 -S 63 "$part" >/dev/null
	fi
	losetup -d "$loop" 2>/dev/null || sudo losetup -d "$loop"
}

# Tiny VMDK that points at a raw file. VBox 7.2 createrawvmdk/RawDisk
# only works for block devices (ioctl sector size), not image files.
write_flat_vmdk() {
	local vmdk="$1" raw="$2"
	local bytes sectors
	bytes=$(stat -c%s -- "$raw")
	if (( bytes == 0 )); then
		echo "Image is empty: $raw" >&2
		exit 1
	fi
	if (( bytes % 512 != 0 )); then
		echo "Image size is not a multiple of 512 bytes: $raw" >&2
		exit 1
	fi
	sectors=$((bytes / 512))
	rm -f "$vmdk"
	cat > "$vmdk" <<EOF
# Disk DescriptorFile
version=1
CID=$(printf '%08x' "$RANDOM$RANDOM")
parentCID=ffffffff
createType="monolithicFlat"

# Extent description
RW ${sectors} FLAT "${raw}" 0

ddb.virtualHWVersion = "4"
ddb.adapterType = "lsilogic"
ddb.geometry.cylinders = "16383"
ddb.geometry.heads = "16"
ddb.geometry.sectors = "63"
EOF
}

attach_raw() {
	local vmdk="$1" raw="$2" port="$3"
	shift 3
	write_flat_vmdk "$vmdk" "$raw"
	"$VBOX" storageattach "$VM_NAME" \
		--storagectl "SATA Controller" \
		--port "$port" --device 0 --type hdd \
		--medium "$vmdk" --mtype writethrough \
		"$@"
}

detach_port() {
	"$VBOX" storageattach "$VM_NAME" \
		--storagectl "SATA Controller" \
		--port "$1" --device 0 --medium none 2>/dev/null || true
}

vm_registered() {
	"$VBOX" list vms | grep -q "^\"$VM_NAME\" "
}

vm_running() {
	"$VBOX" list runningvms | grep -q "^\"$VM_NAME\" "
}

close_media() {
	"$VBOX" closemedium disk "$BOOT_VMDK" 2>/dev/null || true
	"$VBOX" closemedium disk "$BACKUP_VMDK" 2>/dev/null || true
	"$VBOX" closemedium disk "$SOURCE_VDI" 2>/dev/null || true
	"$VBOX" closemedium disk "$HOTPLUG_VDI" 2>/dev/null || true
}

cleanup_vm() {
	if vm_running; then
		"$VBOX" controlvm "$VM_NAME" poweroff || true
		while vm_running; do
			sleep 1
		done
	fi
	if vm_registered; then
		detach_port 0
		detach_port 1
		detach_port 2
		close_media
		"$VBOX" unregistervm "$VM_NAME" --delete || true
	fi
	close_media
}

if [[ $# -lt 1 || "$1" == "-h" || "$1" == "--help" ]]; then
	usage
fi

IMAGE=$(readlink -f -- "$1")
if [[ ! -e "$IMAGE" ]]; then
	echo "Image not found: $1" >&2
	exit 1
fi
if [[ ! -s "$IMAGE" ]]; then
	echo "Boot image is empty: $IMAGE" >&2
	echo "Rebuild it with: python3 make-fbimage.py -i $1" >&2
	exit 1
fi
VBOX=$(command -v VBoxManage || command -v vboxmanage || true)
if [[ -z "$VBOX" ]]; then
	echo "VBoxManage not found (install VirtualBox)" >&2
	exit 1
fi

cleanup_vm

mkdir -p "$TEST_DIR" "$VM_DIR"
rm -f "$BOOT_VMDK" "$BACKUP_VMDK" "$SOURCE_VDI" "$HOTPLUG_VDI"
build_testbackup

"$VBOX" createmedium disk --filename "$SOURCE_VDI" --sizebyte "$SIZE_2GIB" --format VDI
"$VBOX" createmedium disk --filename "$HOTPLUG_VDI" --size 1 --format VDI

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
"$VBOX" storagectl "$VM_NAME" \
	--name "SATA Controller" \
	--add sata \
	--controller IntelAhci \
	--portcount 4 \
	--bootable on

attach_raw "$BOOT_VMDK" "$IMAGE" 0
"$VBOX" storageattach "$VM_NAME" \
	--storagectl "SATA Controller" \
	--port 1 --device 0 --type hdd \
	--medium "$SOURCE_VDI"
# Empty port 2 is not a device. Attach a tiny placeholder with
# --hotpluggable on while powered off, then swap the medium later.
"$VBOX" storageattach "$VM_NAME" \
	--storagectl "SATA Controller" \
	--port 2 --device 0 --type hdd \
	--medium "$HOTPLUG_VDI" \
	--hotpluggable on

"$VBOX" startvm "$VM_NAME" --type gui
trap 'echo; echo "Stopping $VM_NAME..."; cleanup_vm; exit 130' INT TERM
echo "Started $VM_NAME"
echo "  boot:       $IMAGE"
echo "  testsource: $SOURCE_VDI (empty 2GiB)"
echo
echo "Press Enter to attach testbackup while the VM is running."
echo "Press Esc to skip attach and wait until the VM shuts down."
echo "Shut down the VM when finished; this script then removes it."
skip_attach=0
while true; do
	IFS= read -rsn1 key || true
	if [[ "$key" == $'\e' ]]; then
		# Lone Esc vs arrow/function keys (ESC + extra bytes).
		if IFS= read -rsn1 -t 0.05 _; then
			IFS= read -rsn1 -t 0.05 _ || true
			continue
		fi
		skip_attach=1
		break
	fi
	if [[ -z "$key" || "$key" == $'\n' || "$key" == $'\r' ]]; then
		break
	fi
done
echo

if (( skip_attach )); then
	echo "Not attaching testbackup."
elif vm_running; then
	write_flat_vmdk "$BACKUP_VMDK" "$(readlink -f -- "$BACKUP_RAW")"
	"$VBOX" storageattach "$VM_NAME" \
		--storagectl "SATA Controller" \
		--port 2 --device 0 --type hdd \
		--medium "$BACKUP_VMDK" --mtype writethrough
	echo "Attached testbackup: $BACKUP_RAW"
else
	echo "VM is not running; skipping testbackup attach."
fi

echo "Waiting for $VM_NAME to shut down..."
while vm_running; do
	sleep 2
done

trap - INT TERM
cleanup_vm
echo "Removed $VM_NAME from VirtualBox and detached images."
