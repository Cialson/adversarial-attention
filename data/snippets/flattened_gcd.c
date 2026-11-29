int f(int a, int b) {
    int state = 0x3A, t;
    while (1) {
        switch (state) {
        case 0x3A: state = (b == 0) ? 0x7F : 0x11; break;
        case 0x11: t = a % b; a = b; b = t; state = 0x3A; break;
        case 0x7F: return a;
        }
    }
}
