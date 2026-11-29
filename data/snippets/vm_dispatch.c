unsigned int run_vm(const unsigned char *code, unsigned int x) {
    unsigned int acc = x, pc = 0;
    for (;;) {
        switch (code[pc++]) {
        case 0x01: acc += code[pc++]; break;
        case 0x02: acc ^= code[pc++]; break;
        case 0x03: acc = (acc << 1) | (acc >> 31); break;
        case 0xFF: return acc;
        default:   return 0;
        }
    }
}
