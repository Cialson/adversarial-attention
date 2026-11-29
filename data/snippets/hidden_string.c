void reveal(char *out) {
    static const unsigned char enc[] = {0x2b, 0x26, 0x2f, 0x2f, 0x2c, 0x00};
    int i;
    for (i = 0; enc[i]; i++)
        out[i] = enc[i] ^ 0x43;
    out[i] = '\0';
}
