void rc4_init(unsigned char S[256], const unsigned char *key, int klen) {
    int i, j = 0;
    for (i = 0; i < 256; i++)
        S[i] = (unsigned char)i;
    for (i = 0; i < 256; i++) {
        j = (j + S[i] + key[i % klen]) & 0xFF;
        unsigned char t = S[i]; S[i] = S[j]; S[j] = t;
    }
}
