/* zd */
/* Written for POSIX + gcc */
/* Author: Markus Thilo */
/* E-mail: markus.thilo@gmail.com */
/* License: GPL-3 */

/* Version */
const char *VERSION = "1.0.2_2026-03-13";

#include <stdlib.h>
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <time.h>
#include <sys/stat.h>

/* Parameters to the target (file or device) */
typedef struct target_t {
	char *path;	// string with path to device or file
    FILE *file;	// file handler
	size_t size;	// the full size to work
	size_t offset;	// offset to start
	size_t omit;	// the number of bytes to skip at the end
	size_t ptr; // pointer to position in file
	int64_t blocks;	// number of full blocks
	size_t leftbytes;	// number of bytes afte last full block
} target_t;

/* Options for the wiping process */
typedef struct config_t {
	size_t bs;			// size of blocks in bytes
	size_t bs64;		// size of blocks in 64 bit chunks (=bs/8)
	int btg;			// if true, overwrite all bytes, do not check if already wiped
	uint8_t value;		// value to write and/or verify
	uint64_t value64;	// value expanded to 64 bits = 8 bytes
	uint8_t *block;		// block to write
} config_t;

/* To handle bad blocks */
typedef struct badblocks_t {
	int read;			// read errors
	int write;			// write errors
	int diff;			// different from value
	int max;			// maximum number of bad block allowed
	int retry;			// how many read/write retries before handled as bad
} badblocks_t;

time_t glob_time;	// global variable to messure time zd ran

/* Print help text */
void help(const int r) {
	printf(
		"\n"
		"              000\n"
		"              000\n"
		"              000\n"
		"00000000  0000000\n"
		"   0000  0000 000\n"
		"  0000   000  000\n"
		" 0000    0000 000\n"
		"00000000  0000000\n"
		"\n"
		"v%s\n"
		"\n"
		"Wipe block device, partition, file etc.\n"
		"\n"
		"Usage:\n"
		"zd [OPTIONS] TARGET \n"
		"(or zd -h for this help)\n\n"
		"TARGET:\n"
		"    Physical drive or file\n"
		"\n"
		"OPTIONS (optional):\n"
		"    -a : overwrite all bytes, do not check if already wiped\n"
		"    -b BLOCK_SIZE : block size for read and write (default is 4096, n*4096 <= 1048576)\n"
		"    -e BYTES : number of bytes to omit at the end of the target (default is 0)\n"
		"    -f VALUE : write this byte given in hex instead of 0\n"
		"    -g BLOCKS : guess if target is clean, BLOCKS is the number of blocks to check\n"
		"    -m MAX_BAD_BLOCKS : abort after bad blocks (default: 200)\n"
		"    -o OFFSET : skip OFFSET bytes at the beginning of the target (default: 0)\n"
		"    -r MAX_RETRIES : maximum retries after read or write error (default: 200)\n"
		"    -e BYTES : number of bytes to omit at the end of the target (default is 0)\n"
		"    -f VALUE : write this byte given in hex instead of 0\n"
		"    -g BLOCKS : guess if target is clean, BLOCKS is the number of blocks to check\n"
		"    -m MAX_BAD_BLOCKS : abort after bad blocks (default: 200)\n"
		"    -o OFFSET : skip OFFSET bytes at the beginning of the target (default: 0)\n"
		"    -r MAX_RETRIES : maximum retries after read or write error (default: 200)\n"
		"    -v : verify, do not wipe\n"
		"    -x : 2-pass wipe (1st pass writes random bytes)\n"
		"\n"
		"Example:\n"
		"zd-win.exe \\\\.\\PHYSICALDRIVE2\n"
		"\n"
		"Disclaimer:\n"
		"The author is not responsible for any loss of data.\n"
		"Obviously, this tool is dangerous as it is designed to erase data.\n"
		"\n"
		"Author: Markus Thilo\n"
		"License: GPL-3\n"
		"This CLI tool is part of the FallbackImager project:\n"
		"https://codeberg.org/markusthilo/FallbackImager\n"
		"\n", VERSION
	);
	exit(r);
}

/* Set file pointer to given offset */
void set_pointer(target_t *target, const size_t offset) {
	const size_t position = target->ptr + offset;
	if ( fseek(target->file, position, SEEK_SET) != 0 ) {
		fprintf(stderr, "Error: could not point to position %ld in %s\n", position, target->path);
		fclose(target->file);
		sysexit(1);
	}
}

/* Set file pointer to 0 = beginning */
void reset_pointer(target_t *target) {
	target->ptr = target->offset;
	if ( fseek(target->file, target->ptr, SEEK_SET) != 0 ) {
		fprintf(stderr, "Error: could not point to the offset %lld of %s\n",
			target->offset, target->path);
		fclose(target->file);
		sysexit(1);
	}
}

/* Check if block is wiped */
int check_block(const uint64_t *block, const config_t *conf){
	for (int i=0; i<conf->bs64; i++) if ( block[i] != conf->value64 ) return -1;
	return 0;
}

/* Check if given quantity of bytes is wiped */
int check_bytes(const uint8_t *block, const config_t *conf, const size_t bs){
	for (int i=0; i<bs; i++) if ( block[i] != conf->value ) return -1;
	return 0;
}

/* Print bad blocks to stderr */
void bad_blocks_error(const badblocks_t *badblocks) {
	fprintf(stderr, ": found ");
	if ( badblocks->write > 0 ) fprintf(stderr, "%d write error(s) occured, ", badblocks->write);
	if ( badblocks->read > 0 ) fprintf(stderr, "%d read error(s) occured, ", badblocks->read);
	if ( badblocks->diff > 0 ) fprintf(stderr, "%d differing block(s), ", badblocks->diff);
}

/* Check for too many bad blocks */
void check_max_bad_blocks(target_t *target, const badblocks_t *badblocks) {
	if ( badblocks->read + badblocks->write + badblocks->diff <= badblocks->max ) return;
	fclose(target);
	fprintf(stderr, "\nError");
	bad_blocks_error(badblocks);
	fprintf(stderr, "aborting\n");
	sysexit(1);
}

/* Reset bad blocks counters to 0 */
void reset_badblocks(badblocks_t *badblocks) {
	badblocks->read = 0;
	badblocks->write = 0;
	badblocks->diff = 0;
}

/* Handle unwiped block */
void wipe_error(target_t *target, badblocks_t *badblocks) {
	badblocks->diff++;	// increase wipe errors
	check_max_bad_blocks(target, badblocks);
}



/* Handle read error */
void read_error(target_t *target, const config_t *conf, badblocks_t *badblocks, const size_t bs) {
	uint8_t *block = malloc(bs);
	for (int pass=0; pass<badblocks->retry; pass++) {	// loop retries
		set_pointer(target, 0);
		if ( fread(block, bs, 1, target->file) == 1 ) {
			free(block);
			return;
		}
	}
	free(block);
	badblocks->read++;	// increase read errors
	check_max_bad_blocks(target, badblocks);
	set_pointer(target, bs);	// point to next block
}

/* Handle write error */
void write_error(target_t *target, const config_t *conf, badblocks_t *badblocks, const size_t bs) {

	for (int pass=0; pass<badblocks->retry; pass++) {	// loop retries
		set_pointer(target, 0);
		if ( fwrite(conf->block, bs, 1, target->file) == 1 ) return;
	}
	badblocks->write++;	// increase write errors
	check_max_bad_blocks(target, badblocks);
	set_pointer(target, bs);	// point to next block
}

/* Print target, block size, offset, left bytes and value */
void print_parameters(target_t *target, const config_t *conf) {
	printf(" %s\nBlock size: %lld bytes\nOffset: %lld bytes\nOmit at end: %lld bytes\nByte value: 0x%02x\n",
		target->path, conf->bs, target->offset, target->omit, conf->value);
}

/* Print human readable size */
void print_size(const LONGLONG size) {
	if ( size < 0x400LL ) printf("%lld bytes", size);
	else if ( size < 0x100000LL ) printf("%lld KiB", size>>10);
	else if ( size < 0x40000000LL ) printf("%lld MiB", size>>20);
	else if ( size < 0x10000000000LL ) printf("%lld GiB", size>>30);
	else if ( size < 0x4000000000000LL ) printf("%lld TiB", size>>40);
	else printf("%lld PiB", size>>50);
}

/* Print time */
void print_time(time_t t) {
	int hours = t / 3600;
	t -= hours * 3600;
	int minutes = t / 60;
	t -= minutes * 60;
	printf("%02d:%02d:%02d", hours, minutes, t);
}

/* Print time pass took */
void print_proc_time(const time_t start_time) {
	printf(" took ");
	print_time(time(NULL) - start_time);
	printf("\n");
}







/* Print progress */
clock_t print_progress(const target_t *target) {
	printf("\r...%*d%% / %*ld of%*ld bytes",
		4, (int)((100*target->ptr)/target->size), 20, target->ptr, 20, target->size);
	fflush(stdout);
	return time(NULL);
}

/* Wipe target, overwrite all */
void wipe_all(target_t *target, const config_t *conf, badblocks_t *badblocks) {
	if ( target->size >= conf->bs ) {
		clock_t now = print_progress(target);
		for (off_t bc=0; bc<target->blocks; bc++) {
			if ( fwrite(conf->block, conf->bs, 1, target->file) != 1 )
				write_error(target, conf, badblocks, conf->bs);
			if ( time(NULL) > now ) now = print_progress(target);
			target->ptr += conf->bs;
		}
	}
	if ( target->leftbytes > 0 )
		if ( fwrite(conf->block, target->leftbytes, 1, target->file) != 1 )
				write_error(target, conf, badblocks, target->leftbytes);
	target->ptr = target->size;
	print_progress(target);
}

/* Convert value of a command line argument to integer >= 0, return -1 if NULL */
int uint_arg(const char *value, const char arg) {
	if ( value == NULL ) return -1;
	int res = atoi(value);
	if ( res >= 1 ) return res;
	if ( strcmp(value, "0") == 0 ) return 0;
	fprintf(stderr, "Error: -%c needs an unsigned integer value\n", arg);
	sysexit(1);
}

/* Main function - program starts here */
int main(int argc, char **argv) {
	if ( ( argc > 1 )	// show help
	&& ( ( ( argv[1][0] == '-' ) && ( argv[1][1] == '-' ) && ( argv[1][2] == 'h' ) )
	|| ( ( argv[1][0] == '-' ) && ( argv[1][1] == 'h' ) ) ) ) help(0);
	else if ( argc < 2 ) help(1);	// also show help if no argument is given but return with exit(1)
	time(&glob_time);	// start messsuring time
	char opt;	// command line options
	target_t target;	// drive or file
	config_t conf;	// options for wipe process
	badblocks_t badblocks;	// to abort after n bad blocks
	time_t start_time;	// to measure time
	int todo = 0;	// 0 = selective wipe, 1 = all blocks, 2 = 2pass, 3 = verify
	char *barg = NULL, *farg = NULL, *marg = NULL, *rarg = NULL;	// pointer to command line args
	while ((opt = getopt(argc, argv, "avxb:f:m:r:")) != -1)	// command line arguments
		switch (opt) {
			case 'a': if ( todo == 0 ) { todo = 1; break; }
			case 'x': if ( todo == 0 ) { todo = 2; break; }
			case 'v': if ( todo == 0 ) { todo = 3; break; }
				fprintf(stderr, "Error: too many arguments\n");
				exit(1);
			case 'b': barg = optarg; break;	// get blocksize
	        case 'f': farg = optarg; break;	// get value to write and/or verify
			case 'm': marg = optarg; break;	// get value for max badb locks
			case 'r': rarg = optarg; break;	// get value for max retries
			case '?':
				switch (optopt) {
					case 'b': fprintf(stderr, "Error: option -b requires a value (blocksize)\n"); exit(1);
					case 'f': fprintf(stderr, "Error: option -f requires a value (hex integer)\n"); exit(1);
					default: help(1);
				}
			default: help(1);
		}
	if ( argc != optind+1 ) {	// check if there is one input file
		fprintf(stderr, "Error: one device or file to wipe is required\n");
		exit(1);
	}
	target.path = argv[optind];
	int bvalue = uint_arg(barg, 'b');
	if  ( bvalue == -1 ) conf.bs = 4096;	// default
	else if ( bvalue < 512 || bvalue > 32768 || bvalue % 512 != 0 ) {
		fprintf(stderr, "Error: block size has to be n * 512, >=512 and <=32768\n");
		exit(1);
	} else conf.bs = bvalue;
	conf.bs64 = conf.bs >> 3;	// number of 64 bit blocks = block size / 8
	conf.block = malloc(conf.bs);
	conf.value = 0;	//	default is to wipe with zeros
	conf.value64 = 0;
	if ( farg != NULL ) {
		unsigned long int fvalue = strtoul(farg, NULL, 16);
		if ( fvalue < 0 || fvalue > 0xff ) {	// check for 8 bits
			fprintf(stderr, "Error: value has to be inbetween 0 and 0xff\n");
			exit(1);
		}
		conf.value = (char) fvalue;
		memset(&conf.value64, conf.value, sizeof(conf.value64));
	}
	badblocks.max = uint_arg(marg, 'm');
	if ( badblocks.max == -1 ) badblocks.max = 200;	// default
	badblocks.retry = uint_arg(rarg, 'r');
	if ( badblocks.retry == -1 ) badblocks.retry = 200;	// default
	open_target(&target, "rb");	// determin size


/* Open file/device */
void open_target(target_t *target, char *mode) {
	target->file = fopen(target->path, mode);
	if ( target->file == NULL ) {
		fprintf(stderr, "Error: could not open %s\n", target->path);
		sysexit(1);
	}
	target->ptr = 0;
}



	fseek(target.file, 0, SEEK_END);
	target.size = ftell(target.file);
	fclose(target.file);
	if ( target.size <= 0 ) {
		if ( target.size == 0 ) fprintf(stderr, "Error: size of target seems to be 0 or you have no access\n");
		else fprintf(stderr, "Error: could not determin size of target\n");
		exit(1);
	}
	target.blocks = target.size / conf.bs;	// full blocks
	target.leftbytes = target.size % conf.bs;
	badblocks.cnt = 0;
	badblocks.offsets = malloc(sizeof(size_t) * badblocks.max);
	badblocks.errors = malloc(sizeof(char) * badblocks.max);
	time(&start_time);
	switch (todo) {
		case 0:	// normal/selective wipe
			memset(conf.block, conf.value, conf.bs);
			size_t negbs = -1 * conf.bs;
			printf("Pass 1 of 2, wiping %s\n", target.path);
			open_target(&target, "rb+");
			if ( target.size >= conf.bs ) {
				uint64_t *block = malloc(conf.bs);
				clock_t now = print_progress(&target);
				for (size_t bc=0; bc<target.blocks; bc++) {
					if ( fread(block, conf.bs, 1, target.file) != conf.bs || check_block(block, &conf) == -1 ) {
						move_pointer(&target, negbs);	// overwrite block/page
						if ( fwrite(conf.block, conf.bs, 1, target.file) != 1 )
							write_error(&target, &conf, &badblocks, conf.bs);
					}
					if ( time(NULL) > now ) now = print_progress(&target);
					target.ptr += conf.bs;
				}
				if ( target.leftbytes > 0 ) {
					uint8_t *block = malloc(target.leftbytes);
					if ( fread(block, target.leftbytes, 1, target.file) != target.leftbytes
						|| check_bytes(block, &conf, target.leftbytes) == -1 ) {
							move_pointer(&target, negbs);	// overwrite block/page
							if ( fwrite(conf.block, target.leftbytes, 1, target.file) != 1)
								write_error(&target, &conf, &badblocks, target.leftbytes);
					}
				}
			}
			target.ptr = target.size;
			print_progress(&target);
			break;


		case 0: // normal/selective wipe
			printf("Purging blocks/pages of");
			print_parameters(&target, &conf);
			reset_pointer(&target);
			if ( target.size >= conf.bs ) {
				uint64_t *block = malloc(conf.bs);
				clock_t now = print_progress(&target, start_time);
				for (int64_t bc=0; bc<target.blocks; bc++) {

					if ( fread(block, conf.bs, 1, target.file) != conf.bs )
					
					|| check_block(block, &conf) == -1 ) {
					if ( !ReadFile(target.file, block, conf.bs, &ret, NULL)
							|| ret != conf.bs
							|| check_block(block, &conf) == -1
					) {     // overwrite block/page
							set_pointer(&target, 0);
							OVERLAPPED overlapped = {0};
							overlapped.Offset = (DWORD)(target.ptr & 0xFFFFFFFF);
							overlapped.OffsetHigh = (DWORD)(target.ptr >> 32);
							if ( !WriteFile(target.file, conf.block, conf.bs, &ret, &overlapped) || ret != conf.bs )
									write_error(&target, &conf, &badblocks, conf.bs);
					}
					if ( time(NULL) > now ) now = print_progress(&target, start_time);
					target.ptr += conf.bs;
			}
			if ( target.leftbytes > 0 ) {
					BYTE *block = malloc(target.leftbytes);
					DWORD ret;      // to get number of returned bytes


					
					if ( !ReadFile(target.file, block, target.leftbytes, &ret, NULL)
							|| ret != target.leftbytes
							|| check_bytes(block, &conf, target.leftbytes) == -1
					) {     // overwrite block/page
							set_pointer(&target, 0);
							if ( !WriteFile(target.file, conf.block, target.leftbytes, &ret, NULL)
									|| ret != target.leftbytes ) write_error(&target, &conf, &badblocks, target.leftbytes);
					}
				}
			}
			target.ptr = target.size;
			print_progress(&target, start_time);
			printf("\nDone, wiping");
			break;
		case 1: // wipe all blocks (-a)
			printf("Erasing all data of");
			print_parameters(&target, &conf);
			wipe_all(&target, &conf, &badblocks, start_time);
			printf("\nDone, wiping");
			break;
		case 2: // 2-pass wipe (-x)
			printf("Erasing (2x) all data of");
			print_parameters(&target, &conf);
			printf("Wipe pass 1 of 2\n");
			for (int i=0; i<conf.bs; i++) conf.block[i] = (BYTE)rand();
			wipe_all(&target, &conf, &badblocks, start_time);
			printf("\n1st pass");
			print_proc_time(start_time);
			if ( badblocks.read + badblocks.write + badblocks.diff > 0 ) {
				fprintf(stderr, "Warning");
				bad_blocks_error(&badblocks);
				fprintf(stderr, "continuing anyway\n");
			}
			reset_pointer(&target);
			reset_badblocks(&badblocks);
			time(&start_time);
			memset(conf.block, conf.value, conf.bs);
			printf("Wipe pass 2 of 2\n");
			wipe_all(&target, &conf, &badblocks, start_time);
			printf("\nDone, 2nd pass");
			break;
		case 3: // verify (-v)
			printf("Probing for differing bytes in");
			print_parameters(&target, &conf);
			if ( target.size >= conf.bs ) {
				int ret;      // to check the returned number of bytes
				uint64_t *block = malloc(conf.bs);
				clock_t now = print_progress(&target, start_time);
				for (int64_t bc=0; bc<target.blocks; bc++) {
					if ( fread(block, conf.bs, 1, target.file) != conf.bs )
						read_error(&target, &conf, &badblocks, conf.bs);
					else if ( check_block(block, &conf) == -1 ) wipe_error(&target, &badblocks);
					if ( time(NULL) > now ) now = print_progress(&target, start_time);
					target.ptr += conf.bs;
				}
			}
			if ( target.leftbytes > 0 ) {
				uint8_t *block = malloc(target.leftbytes);
				if ( fread(block, target.leftbytes, 1, target.file) != target.leftbytes )
					read_error(&target, &conf, &badblocks, target.leftbytes);
				else if ( check_bytes(block, &conf, target.leftbytes) == -1 ) wipe_error(&target, &badblocks);
				target.ptr = target.size;
			}
			print_progress(&target, start_time);
			printf("\nDone, verification");
			break;
		case 4: // guess (-g)
			printf("Checking %d blocks of", conf.btg);
			print_parameters(&target, &conf);
			uint64_t *block = malloc(conf.bs);
			clock_t now = print_progress(&target, start_time);
			size_t qt = target.size / conf.btg;
			for (int64_t bc=0; bc<conf.btg; bc++) {
				set_pointer(&target, qt * bc);
				if ( fread(block, target.leftbytes, 1, target.file) != target.leftbytes )
					read_error(&target, &conf, &badblocks, conf.bs);
				else if ( check_block(block, &conf) == -1 ) wipe_error(&target, &badblocks);
				if ( time(NULL) > now ) {
					float percent = (bc * 100) / conf.btg;
					printf("\r... %d%%, %d / %d blocks, ", (int)percent, bc, conf.btg);
					time_t passed = time(NULL) - start_time;
					print_time(passed);
					if  ( percent > 0 ) {
						time_t remain = ( passed * (100 - percent) ) / percent;
						printf(", ETA ");
						print_time(remain);
					} else printf("              ");
					now = time(NULL);
				}
			}
			printf("\nDone, check");
			break;
		default:        // something went very wrong when arriving here
			fprintf(stderr, "Error: unimplemented task / option (todo = %d)\n", todo);
			exit(1);
	}
	print_proc_time(start_time);
	close_target(&target);
	if ( badblocks.read + badblocks.write + badblocks.diff > 0 ) {
			fprintf(stderr, "Warning");
			bad_blocks_error(&badblocks);
			fprintf(stderr, "target is not clean\n");
			exit(1);
	}
	if ( todo == 3 ) printf("Verification was successful\n");
	else if ( todo == 4 ) printf("%d verified blocks were clean\n", conf.btg);
	sysexit(0);
}
