// Compiling untrusted code is a risk too: the preprocessor reads /dev/zero forever.
#include "/dev/zero"
int main() {}
