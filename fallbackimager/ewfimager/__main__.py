#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from argparse import ArgumentParser
from pathlib import Path
from getpass import getpass
from classes.coreutils import CoreUtils
from ewfverify import EwfVerify
from . import EwfAcquire

if __name__ == '__main__':
	arg_parser = ArgumentParser(description="CLI for EwfAcquire")
	arg_parser.add_argument('-a', '--codepage', type=str,
		choices=(
			'ascii', 'windows-874', 'windows-932', 'windows-936', 'windows-949',
			'windows-950', 'windows-1250', 'windows-1251', 'windows-1252',
			'windows-1253', 'windows-1254', 'windows-1255', 'windows-1256',
			'windows-1257', 'windows-1258'),
		help='Codepage of header section (default: ascii)', metavar='STRING'
	)
	arg_parser.add_argument('-b', '--chunk_size', type=int,
		choices=(16, 32, 64, 128, 256, 512, 1024, 2048, 4096, 8192, 16384, 32768),
		help='Secify the number of sectors to read at once (per chunk. default: 64)',
		metavar='INTEGER'
	)
	arg_parser.add_argument('-B', '--bytes_to_acquire',
		help='specify the number of bytes to acquire (default is all bytes)', metavar='BYTES'
	)
	arg_parser.add_argument('-c', '--compression', type=str,
		choices=('none', 'empty-block', 'fast', 'best'),
		help='Compression level (default: none)', metavar='STRING'
	)
	arg_parser.add_argument('-C', '--case_number', type=str, help='Case number', metavar='STRING')
	arg_parser.add_argument('-d', '--digest_type', type=str, choices=('sha1', 'sha256'),
		help='Calculate additional digest (hash) types besides md5', metavar='STRING'
	)
	arg_parser.add_argument('-D', '--description', type=str,
		help='Description (required, e.g. drive number, example: "PC01_HD01")', metavar='STRING'
	)
	arg_parser.add_argument('-e', '--examiner_name', type=str, help='Examiner name', metavar='STRING')
	arg_parser.add_argument('-E', '--evidence_number', type=str, help='Evidence number', metavar='STRING')
	arg_parser.add_argument('-f', '--ewf_format', type=str,
		choices=('ewf', 'smart', 'ftk', 'encase2', 'encase3', 'encase4', 'encase5',
		'encase6', 'encase7', 'encase7-v2', 'linen5', 'linen6', 'linen7', 'ewfx'),
		help='Specify the EWF file format to write to (default: encase6)', metavar='STRING'
	)
	arg_parser.add_argument('-g', '--error_granularity', type=int,
		help='specify the number of sectors to be used as error granularity', metavar='INTEGER'
	)
	arg_parser.add_argument('-m', '--media_type', type=str, choices=('fixed', 'removable', 'optical', 'memory'),
		help='Media type (default is fixed)', metavar='STRING'
	)
	arg_parser.add_argument('-M', '--media_flags', type=str, choices=('logical', 'physical'),
		help='Specify the media flags, options: logical, physical (try to detect if not set)',
		metavar='STRING'
	)
	arg_parser.add_argument('-N', '--notes', type=str,
		help='Notes, e.g. used write blocker', metavar='STRING'
	)
	arg_parser.add_argument('-o', '--offset', type=int,
		help='Specify the offset to start to acquire (default is 0)', metavar='BYTES'
	)
	arg_parser.add_argument('-p', '--process_buffer_size', type=int,
		help='Specify the process buffer size (default is the chunk size)', metavar='INTEGER'
	)
	arg_parser.add_argument('-P', '--bytes_per_sector', type=int,
		help='Specify the number of bytes per sector (default is 512, set to override the automatic detection)',
		metavar='BYTES'
		)
	arg_parser.add_argument('-r', '--read_error_retries', type=int,
		help = 'Specify the number of retries when a read error occurs (default is 2)',
		metavar='INTEGER'
	)
	arg_parser.add_argument('-R', '--resume', help='Resume acquiry at a safe point (if something went wrong before)')
	arg_parser.add_argument('-s', '--swap_byte_pairs', action='store_true', help='Swap byte pairs of the media data (from AB to BA)')
	arg_parser.add_argument('-S', '--segment_size', type=str,
			help='Segment file size in MiB, GiB, TiB, max or integer n where segment_size = source_size / n (default is 1.4 GiB)',
			metavar='STRING/GiB/MiB/INTEGER'
		)
	arg_parser.add_argument('-t', '--target', type=Path, required=True,
			help='Specify the target file (without extension) to write to', metavar='FILE'
		)
	arg_parser.add_argument('-T', '--toc', type=Path,
		help='Specify the file containing the table of contents (TOC) of an optical disc (CUE format)',
		metavar='FILE'
	)
	arg_parser.add_argument('-v', '--verify', action='store_true', help='Run ewfverify after ewfacquire has finished')
	arg_parser.add_argument('-w', '--zero_sectors', action='store_true', help='Zero sectors on read error (mimic EnCase like behavior)')
	arg_parser.add_argument('-x', '--unbuffered', action='store_true', help='Use the chunk data instead of the buffered read and write functions.')
	arg_parser.add_argument('-2', '--secondary_target', type=Path,
		help='Specify the secondary target file (without extension) to write to', metavar='FILE'
	)
	arg_parser.add_argument('source', nargs='+', type=Path,
			help='The source file(s), device, partition or anything else that works with ewfacquire',
			metavar='FILE'
		)
	args = arg_parser.parse_args()
	try:
		coreutils = CoreUtils()
	except:
		coreutils = None
		for msg in ('Root privileges required, enter password', 'Wrong password, try again', 'Wrong again, last try'):
			print(msg)
			try:
				coreutils = CoreUtils(password=getpass())
			except:
				continue
			else:
				break
			if not coreutils:
				raise OSError('No valid password given')
	ewfacquire = EwfAcquire(args.source, args.target,
		codepage = args.codepage,
		chunk_size = args.chunk_size,
		bytes_to_acquire = args.bytes_to_acquire,
		compression = args.compression,
		case_number = args.case_number,
		digest_type = args.digest_type,
		description = args.description,
		examiner_name = args.examiner_name,
		evidence_number = args.evidence_number,
		ewf_format = args.ewf_format,
		error_granularity = args.error_granularity,
		media_type = args.media_type,
		media_flags = args.media_flags,
		notes = args.notes,
		offset = args.offset,
		process_buffer_size = args.process_buffer_size,
		bytes_per_sector = args.bytes_per_sector,
		read_error_retries = args.read_error_retries,
		resume = args.resume,
		swap_byte_pairs = args.swap_byte_pairs,
		segment_size = args.segment_size,
		toc = args.toc,
		zero_sectors = args.zero_sectors,
		unbuffered = args.unbuffered,
		target2 = args.secondary_target,
		coreutils = coreutils,
	)
	ewfacquire.run()
	if args.verify:
		ewfverify = EwfVerify([args.target.with_suffix('.E01')], ewfacquire.log,
			codepage = args.codepage,
			digest_type = args.digest_type,
			process_buffer_size = args.process_buffer_size,
			zero_sectors = args.zero_sectors,
			unbuffered = args.unbuffered
		)
		ewfverify.run()
	ewfacquire.finish()
