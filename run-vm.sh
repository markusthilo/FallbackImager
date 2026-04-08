#!/bin/bash

VM_NAME="Fallbackup"
RAW_IMG="fallback.img" # Update this path
VM_DIR="$HOME/VirtualBox VMs/$VM_NAME"

# Create and launch VM
vboxmanage createvm --name "$VM_NAME" --ostype "Debian_64" --register --basefolder "$HOME/VirtualBox VMs"
vboxmanage modifyvm "$VM_NAME" --memory 2048 --vram 128 --ioapic on --cpus 2 --firmware efi
vboxmanage storagectl "$VM_NAME" --name "SATA Controller" --add sata --controller IntelAhci
mkdir -p "$VM_DIR"
vboxmanage convertfromraw "$RAW_IMG" "$VM_DIR/boot_disk.vdi" --format VDI
vboxmanage storageattach "$VM_NAME" --storagectl "SATA Controller" --port 0 --device 0 --type hdd --medium "$VM_DIR/boot_disk.vdi"
vboxmanage modifyvm "$VM_NAME" --boot1 disk
vboxmanage startvm "$VM_NAME" --type gui
