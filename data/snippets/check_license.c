int check_license(const char *s) {
    unsigned int h = 5381;
    if (strlen(s) != 16) return 0;
    for (int i = 0; i < 16; i++)
        h = ((h << 5) + h) ^ (unsigned char)s[i];
    return h == 0x9E3779B9u;
}
