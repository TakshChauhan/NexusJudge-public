#include <unistd.h>
// Burns no CPU, so only the wall-clock limit can stop it.
int main() {
    for (;;) sleep(1);
}
