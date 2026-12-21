/* Minimal newlib syscall/retarget layer for GCC (hqbuddy SoC templates). */
#include <errno.h>
#include <stdint.h>
#include <sys/stat.h>

extern unsigned char UartPutc(unsigned char ch);
extern unsigned char UartGetc(void);
extern char end;
extern char __heap_limit;

static char *heap_end;

void *_sbrk(int incr)
{
    char *prev;
    if (heap_end == 0)
        heap_end = &end;
    prev = heap_end;
    if (heap_end + incr > &__heap_limit) {
        errno = ENOMEM;
        return (void *)-1;
    }
    heap_end += incr;
    return prev;
}

int _write(int fd, char *ptr, int len)
{
    int i;
    (void)fd;
    for (i = 0; i < len; i++)
        UartPutc((unsigned char)ptr[i]);
    return len;
}

int _read(int fd, char *ptr, int len)
{
    if (fd != 0 || len <= 0)
        return 0;
    ptr[0] = (char)UartGetc();
    return 1;
}

int _close(int fd) { (void)fd; return -1; }

int _fstat(int fd, struct stat *st)
{
    (void)fd;
    if (st)
        st->st_mode = S_IFCHR;
    return 0;
}

int _isatty(int fd) { (void)fd; return 1; }
int _lseek(int fd, int ptr, int dir) { (void)fd; (void)ptr; (void)dir; return 0; }
int _kill(int pid, int sig) { (void)pid; (void)sig; errno = EINVAL; return -1; }
void _exit(int status) { (void)status; for (;;) { } }
int _getpid(void) { return 1; }
