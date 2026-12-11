/* Collision trace kernel of tools/navgen.py (Clip.contents / Clip._trace1) in C: same expression order, IEEE doubles, so the
   results are bit-identical to the Python reference (tools/gstrace.py compares both before it switches over).
   Linux:   gcc -O2 -fPIC -shared -ffp-contract=off -fno-fast-math -o gstrace.so gstrace.c
   Windows: x86_64-w64-mingw32-gcc -O2 -shared -ffp-contract=off -fno-fast-math -static-libgcc -o gstrace.dll gstrace.c
   No fused multiply-add, no reordering: both would change the last bit. See tools/native/build.sh. */
#ifdef _WIN32
#define GS_API __declspec(dllexport)
#else
#define GS_API
#endif
#define SOLID (-2)
#define SKY (-6)
#define EPS 0.03125
typedef struct {
    const double *px, *py, *pz, *pd;
    const int *pt, *npl, *c0, *c1;
} clip_t;
typedef struct {
    const clip_t *c; int head;
    double x1, y1, z1, dx, dy, dz;
    double frac, nx, ny, nz; int startsolid, allsolid;
} tr_t;

GS_API int gs_contents(const clip_t *c, int num, double x, double y, double z) {
    while (num >= 0) {
        int p = c->npl[num]; int t = c->pt[p]; double d;
        if (t == 0) d = c->px[p] > 0 ? x - c->pd[p] : -x - c->pd[p];
        else if (t == 1) d = c->py[p] > 0 ? y - c->pd[p] : -y - c->pd[p];
        else if (t == 2) d = c->pz[p] > 0 ? z - c->pd[p] : -z - c->pd[p];
        else d = c->px[p] * x + c->py[p] * y + c->pz[p] * z - c->pd[p];
        num = d >= 0 ? c->c0[num] : c->c1[num];
    }
    return num;
}

static int rec(tr_t *T, int num, double f1, double f2) {
    const clip_t *c = T->c;
    double ax = 0, ay = 0, az = 0, bx = 0, by = 0, bz = 0, t1, t2; int have = 0, p;
    for (;;) {
        if (num < 0) {
            if (num != SOLID && num != SKY) T->allsolid = 0; else T->startsolid = 1;
            return 1;
        }
        p = c->npl[num];
        if (!have) {
            ax = T->x1 + T->dx * f1; ay = T->y1 + T->dy * f1; az = T->z1 + T->dz * f1;
            bx = T->x1 + T->dx * f2; by = T->y1 + T->dy * f2; bz = T->z1 + T->dz * f2;
            have = 1;
        }
        int t = c->pt[p];
        if (t == 2) { double s = c->pz[p] > 0 ? 1.0 : -1.0; t1 = s * az - c->pd[p]; t2 = s * bz - c->pd[p]; }
        else if (t == 0) { double s = c->px[p] > 0 ? 1.0 : -1.0; t1 = s * ax - c->pd[p]; t2 = s * bx - c->pd[p]; }
        else if (t == 1) { double s = c->py[p] > 0 ? 1.0 : -1.0; t1 = s * ay - c->pd[p]; t2 = s * by - c->pd[p]; }
        else {
            t1 = c->px[p] * ax + c->py[p] * ay + c->pz[p] * az - c->pd[p];
            t2 = c->px[p] * bx + c->py[p] * by + c->pz[p] * bz - c->pd[p];
        }
        if (t1 >= 0 && t2 >= 0) { num = c->c0[num]; continue; }
        if (t1 < 0 && t2 < 0) { num = c->c1[num]; continue; }
        break;
    }
    double frac; int side;
    if (t1 < 0) { frac = (t1 + EPS) / (t1 - t2); side = 1; }
    else { frac = (t1 - EPS) / (t1 - t2); side = 0; }
    frac = frac < 0 ? 0.0 : (frac > 1 ? 1.0 : frac);
    double mf = f1 + (f2 - f1) * frac;
    int near = side == 0 ? c->c0[num] : c->c1[num];
    int far = side == 0 ? c->c1[num] : c->c0[num];
    if (!rec(T, near, f1, mf)) return 0;
    double mx = T->x1 + T->dx * mf, my = T->y1 + T->dy * mf, mz = T->z1 + T->dz * mf;
    int cc = gs_contents(c, far, mx, my, mz);
    if (cc != SOLID && cc != SKY) return rec(T, far, mf, f2);
    if (T->allsolid) return 0;
    double sgn = side == 0 ? 1.0 : -1.0;
    T->nx = c->px[p] * sgn; T->ny = c->py[p] * sgn; T->nz = c->pz[p] * sgn;
    for (;;) {
        cc = gs_contents(c, T->head, T->x1 + T->dx * mf, T->y1 + T->dy * mf, T->z1 + T->dz * mf);
        if (cc != SOLID && cc != SKY) break;
        frac -= 0.1;
        if (frac < 0) break;
        mf = f1 + (f2 - f1) * frac;
    }
    T->frac = (0.0 > mf) ? 0.0 : mf;      /* Python max(mf, 0.0) */
    return 0;
}

/* out: fraction, nx, ny, nz; returns startsolid | allsolid << 1 */
GS_API int gs_trace1(const clip_t *c, int head, double x1, double y1, double z1, double x2, double y2, double z2, double *out) {
    tr_t T; T.c = c; T.head = head; T.x1 = x1; T.y1 = y1; T.z1 = z1;
    T.dx = x2 - x1; T.dy = y2 - y1; T.dz = z2 - z1;
    T.frac = 1.0; T.nx = T.ny = T.nz = 0.0; T.startsolid = 0; T.allsolid = 1;
    rec(&T, head, 0.0, 1.0);
    out[0] = T.frac; out[1] = T.nx; out[2] = T.ny; out[3] = T.nz;
    return T.startsolid | (T.allsolid << 1);
}
