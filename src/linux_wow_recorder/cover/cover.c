/* Draws boxes (black, or a picture) over the recording: a gpu-screen-recorder plugin.
   LWR_COVER is a file: a line per box, "x y w h [picture]", in 10000ths of the frame; a picture
   is raw RGBA, "LWRI" then its width and height as 32-bit numbers. cover.py writes both and
   says how this is built. */
#include <dlfcn.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* gpu-screen-recorder's plugin interface 0.1 (gsr/plugin.h), so building needs no header. */
enum { API_EGL_ES, API_GLX };
typedef struct { unsigned int width, height; } DrawParams;
typedef struct { unsigned int width, height, fps; int color_depth, graphics_api; } InitParams;
typedef struct {
    const char *name;
    unsigned int version;
    void *userdata;
    void (*draw)(const DrawParams *, void *);
    bool (*is_damaged)(void *);
    void (*clear_damage)(void *);
} InitReturn;

typedef unsigned int GLenum, GLuint, GLbitfield;
typedef int GLint, GLsizei;
typedef unsigned char GLboolean;
typedef float GLfloat;

#define GL_FUNCS(X) \
    X(void, Enable, (GLenum)) X(void, Disable, (GLenum)) X(GLboolean, IsEnabled, (GLenum)) \
    X(void, Scissor, (GLint, GLint, GLsizei, GLsizei)) X(void, ClearColor, (GLfloat, GLfloat, GLfloat, GLfloat)) \
    X(void, Clear, (GLbitfield)) X(void, GetIntegerv, (GLenum, GLint *)) X(void, GetFloatv, (GLenum, GLfloat *)) \
    X(void, GenTextures, (GLsizei, GLuint *)) X(void, BindTexture, (GLenum, GLuint)) \
    X(void, DeleteTextures, (GLsizei, const GLuint *)) X(void, TexParameteri, (GLenum, GLenum, GLint)) \
    X(void, TexImage2D, (GLenum, GLint, GLint, GLsizei, GLsizei, GLint, GLenum, GLenum, const void *)) \
    X(void, GenFramebuffers, (GLsizei, GLuint *)) X(void, BindFramebuffer, (GLenum, GLuint)) \
    X(void, DeleteFramebuffers, (GLsizei, const GLuint *)) \
    X(void, FramebufferTexture2D, (GLenum, GLenum, GLenum, GLuint, GLint)) \
    X(void, BlitFramebuffer, (GLint, GLint, GLint, GLint, GLint, GLint, GLint, GLint, GLbitfield, GLenum)) \
    X(GLenum, GetError, (void))
#define DECLARE(ret, name, args) static ret (*gl##name) args;
GL_FUNCS(DECLARE)

#define MAX_BOXES 8
typedef struct { float x, y, w, h; int pw, ph; GLuint tex, fbo; } Box;
static Box boxes[MAX_BOXES];
static int count;

static int load_gl(int glx) {
    void *lib = dlopen(glx ? "libGL.so.1" : "libGLESv2.so.2", RTLD_LAZY | RTLD_LOCAL);
    if (!lib) return 0;
#define LOAD(ret, name, args) if (!(gl##name = (ret (*) args)dlsym(lib, "gl" #name))) return 0;
    GL_FUNCS(LOAD)
    return 1;
}
static void picture(Box *b, const char *path) {
    FILE *f = fopen(path, "rb"); uint32_t head[3]; void *px;
    if (!f) return;
    if (fread(head, 4, 3, f) == 3 && !memcmp(head, "LWRI", 4) && head[1] && head[2] &&
        head[1] <= 8192 && head[2] <= 8192 && (px = malloc((size_t)head[1] * head[2] * 4))) {
        if (fread(px, 4, (size_t)head[1] * head[2], f) == (size_t)head[1] * head[2]) {
            GLint tex, fb;
            glGetIntegerv(0x8069, &tex); glGetIntegerv(0x8CAA, &fb);
            glGenTextures(1, &b->tex); glBindTexture(0x0DE1, b->tex);
            glTexParameteri(0x0DE1, 0x2801, 0x2601); glTexParameteri(0x0DE1, 0x2800, 0x2601);
            glTexImage2D(0x0DE1, 0, 0x8058, head[1], head[2], 0, 0x1908, 0x1401, px);
            glBindTexture(0x0DE1, tex);
            glGenFramebuffers(1, &b->fbo); glBindFramebuffer(0x8CA8, b->fbo);
            glFramebufferTexture2D(0x8CA8, 0x8CE0, 0x0DE1, b->tex, 0);
            glBindFramebuffer(0x8CA8, fb);
            b->pw = head[1]; b->ph = head[2];
        }
        free(px);
    }
    fclose(f);
}
static void draw(const DrawParams *p, void *u) {
    GLint scissor[4], fb; GLfloat clear[4];
    GLboolean on = glIsEnabled(0x0C11);
    glGetIntegerv(0x0C10, scissor); glGetFloatv(0x0C22, clear); glGetIntegerv(0x8CAA, &fb);
    glEnable(0x0C11); glClearColor(0, 0, 0, 1);
    for (int i = 0; i < count; i++) {
        Box *b = &boxes[i];
        int x = b->x * p->width, y = b->y * p->height;
        int w = b->w * p->width + 1.5f, h = b->h * p->height + 1.5f;
        glScissor(x, y, w, h); glClear(0x4000);
        if (b->fbo) {
            /* as big as fits, centred, black around it */
            float s = (float)w / b->pw < (float)h / b->ph ? (float)w / b->pw : (float)h / b->ph;
            int pw = b->pw * s, ph = b->ph * s, px = x + (w - pw) / 2, py = y + (h - ph) / 2;
            glBindFramebuffer(0x8CA8, b->fbo);
            glBlitFramebuffer(0, 0, b->pw, b->ph, px, py, px + pw, py + ph, 0x4000, 0x2601);
        }
    }
    glBindFramebuffer(0x8CA8, fb);
    glScissor(scissor[0], scissor[1], scissor[2], scissor[3]);
    glClearColor(clear[0], clear[1], clear[2], clear[3]);
    if (!on) glDisable(0x0C11);
}
bool gsr_plugin_init(const InitParams *p, InitReturn *ret) {
    const char *path = getenv("LWR_COVER"); char line[5000]; FILE *f;
    if (!path || !load_gl(p->graphics_api == API_GLX) || !(f = fopen(path, "r"))) return false;
    while (count < MAX_BOXES && fgets(line, sizeof line, f)) {
        Box b = {0}; int used = 0, x, y, w, h;   /* whole numbers: no decimal comma to trip on */
        if (sscanf(line, "%d %d %d %d %n", &x, &y, &w, &h, &used) < 4) continue;
        b.x = x / 10000.0f; b.y = y / 10000.0f; b.w = w / 10000.0f; b.h = h / 10000.0f;
        line[strcspn(line, "\r\n")] = 0;
        if (line[used]) picture(&b, line + used);
        boxes[count++] = b;
    }
    fclose(f);
    fprintf(stderr, "lwr cover: %d box(es), %ux%u\n", count, p->width, p->height);
    ret->name = "linux-wow-recorder-cover"; ret->version = 1; ret->draw = draw;
    return true;
}
void gsr_plugin_deinit(void *u) {
    for (int i = 0; i < count; i++) if (boxes[i].fbo) { glDeleteFramebuffers(1, &boxes[i].fbo); glDeleteTextures(1, &boxes[i].tex); }
    count = 0;
}
