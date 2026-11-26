// Esikatselu ilman TouchDesigneria: ajaa aallot.glsl:n WebGL:llä ja pakkaa 10 s silmukan MP4:ksi.
//   node render-esikatselu.js            → esikatselu-aallot.mp4
//   node render-esikatselu.js 0 0.25 0.5 → yksittäiset kuvat (esikatselu-<t>.png)
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const fs = require('fs');
const path = require('path');

const FPS = 30, SECONDS = 10, FRAMES = FPS * SECONDS;
const here = f => path.join(__dirname, f);
const dataUrl = f => 'data:image/png;base64,' + fs.readFileSync(here(f)).toString('base64');

// TouchDesignerin GLSL TOP antaa nämä valmiina; WebGL:ssä ne määritellään itse.
const frag = `#version 300 es
precision highp float;
uniform sampler2D sTD2DInputs[3];
in vec3 vUV;
#define TDOutputSwizzle(c) (c)
` + fs.readFileSync(here('aallot.glsl'), 'utf8');

const pageScript = async ({ frag, images }) => {
  const canvas = document.querySelector('canvas');
  const gl = canvas.getContext('webgl2', { alpha: false, preserveDrawingBuffer: true });
  if (!gl) throw new Error('WebGL2 ei käytettävissä');
  const sh = (type, src) => {
    const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  };
  const prog = gl.createProgram();
  gl.attachShader(prog, sh(gl.VERTEX_SHADER, `#version 300 es
    in vec2 pos; out vec3 vUV;
    void main(){ vUV = vec3(pos * .5 + .5, 0.); gl_Position = vec4(pos, 0., 1.); }`));
  gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, frag));
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
  gl.useProgram(prog);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  const loc = gl.getAttribLocation(prog, 'pos');
  gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);

  gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);                 // kuvan yläreuna = v 1, kuten TD:ssä
  gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);      // esikerrottu alfa, kuten Movie File In TOP
  gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE);
  for (let i = 0; i < images.length; i++) {
    const img = new Image(); img.src = images[i]; await img.decode();
    gl.activeTexture(gl.TEXTURE0 + i);
    gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.uniform1i(gl.getUniformLocation(prog, `sTD2DInputs[${i}]`), i);
  }
  const uPhase = gl.getUniformLocation(prog, 'uPhase');
  window.draw = t => { gl.uniform1f(uPhase, t); gl.drawArrays(gl.TRIANGLES, 0, 3); gl.finish(); };
};

(async () => {
  const browser = await chromium.launch({ args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] });
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
  await page.setContent('<style>html,body{margin:0;overflow:hidden}canvas{display:block}</style><canvas width="1920" height="1080"></canvas>');
  await page.evaluate(pageScript, { frag, images: ['pohja.png', 'maski.png', 'paallys.png'].map(dataUrl) });

  const stills = process.argv.slice(2);
  if (stills.length) {
    for (const t of stills) { await page.evaluate(t => window.draw(t), +t); await page.screenshot({ path: here(`esikatselu-${t}.png`) }); }
  } else {
    const ff = spawn('ffmpeg', ['-y', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', String(FPS), '-c:v', 'png', '-i', '-',
      '-vf', 'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p',
      '-c:v', 'libx264', '-preset', 'slow', '-crf', '14', '-profile:v', 'high',
      '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-color_range', 'tv',
      '-movflags', '+faststart', '-an', here('esikatselu-aallot.mp4')], { stdio: ['pipe', 'inherit', 'inherit'] });
    const done = new Promise((res, rej) => ff.on('close', c => c ? rej(new Error('ffmpeg ' + c)) : res()));
    for (let f = 0; f < FRAMES; f++) {
      await page.evaluate(t => window.draw(t), f / FRAMES);
      const png = await page.screenshot({ type: 'png' });
      if (!ff.stdin.write(png)) await new Promise(r => ff.stdin.once('drain', r));
    }
    ff.stdin.end();
    await done;
  }
  await browser.close();
})().catch(e => { console.error(e.message || e); process.exit(1); });
