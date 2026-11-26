// Kontturi – Kuulas: hitaat aallot tummalla puolella, lasipinta ja logo paikallaan.
// TouchDesigner GLSL TOP, pixel shader.
// Inputit: 0 = pohja.png, 1 = maski.png (valkoinen = aallot näkyvät), 2 = paallys.png (lasipinta + logo, alfa)
// Uniform: uPhase = 0…1, yksi kierros = 10 s. Kaikki liike on kokonaisia jaksoja, joten silmukka on saumaton.

uniform float uPhase;
out vec4 fragColor;

const float TAU = 6.28318530718;
const vec2 RES = vec2(1920.0, 1080.0);

// Yksi nauha: ohut vaalea viiva ja sen alle häipyvä kuulas harso.
float ribbon(vec2 p, float y0, float seed, float dir) {
    float a = TAU * uPhase * dir;
    float y = y0
        + 58.0 * sin(TAU * p.x / 2900.0 + seed * 1.7 + a)
        + 24.0 * sin(TAU * p.x / 1500.0 + seed * 3.1 - a)
        + 10.0 * sin(TAU * p.x /  820.0 + seed * 5.3 + 2.0 * a);
    float d = p.y - y;                                   // > 0 = viivan alapuolella
    float sheet = pow(1.0 - clamp(d / 260.0, 0.0, 1.0), 2.2) * smoothstep(-1.0, 1.0, d);
    float line = 1.0 - smoothstep(0.0, 1.8, abs(d));
    return 0.085 * sheet + 0.20 * line;
}

void main() {
    vec2 uv = vUV.st;
    vec2 p = vec2(uv.x, 1.0 - uv.y) * RES;               // pikselit, origo ylävasemmalla

    vec3 col = texture(sTD2DInputs[0], uv).rgb;
    float mask = texture(sTD2DInputs[1], uv).r;

    float w = 0.0;
    w += ribbon(p, 590.0, 0.0,  1.0);
    w += ribbon(p, 670.0, 1.0, -1.0);
    w += ribbon(p, 745.0, 2.0,  1.0);
    w += ribbon(p, 830.0, 3.0, -1.0);
    w += ribbon(p, 910.0, 4.0,  1.0);

    col = mix(col, vec3(1.0), clamp(w, 0.0, 0.6) * mask);

    vec4 over = texture(sTD2DInputs[2], uv);             // esikerrottu alfa
    col = over.rgb + col * (1.0 - over.a);

    fragColor = TDOutputSwizzle(vec4(col, 1.0));
}
