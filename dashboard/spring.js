// A critically damped spring: no overshoot, and it can be redirected at any moment without a jump,
// because it always starts from its current value and velocity.

export class Spring {
  constructor(value, response = 0.35) {
    this.value = value;
    this.velocity = 0;
    this.target = value;
    this.omega = (2 * Math.PI) / response;
  }

  // Exact solution, so the result doesn't depend on the frame rate.
  step(dt) {
    const d = this.value - this.target;
    const k = this.velocity + this.omega * d;
    const decay = Math.exp(-this.omega * dt);
    this.value = this.target + (d + k * dt) * decay;
    this.velocity = (this.velocity - this.omega * k * dt) * decay;
    if (this.settled) this.jump(this.target);
  }

  get settled() {
    return Math.abs(this.value - this.target) < 0.001 && Math.abs(this.velocity) < 0.01;
  }

  jump(value) {
    this.value = this.target = value;
    this.velocity = 0;
  }
}

const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

// Returns go(target): moves a value there with a spring, calling draw(value) on every frame.
export function animated(initial, draw) {
  const spring = new Spring(initial);
  let last = 0;
  let frame = 0;
  draw(initial);
  function tick(time) {
    spring.step(Math.min((time - last) / 1000, 0.064));
    last = time;
    draw(spring.value);
    frame = spring.settled ? 0 : requestAnimationFrame(tick);
  }
  return (target) => {
    if (reduced()) {
      cancelAnimationFrame(frame);
      frame = 0;
      spring.jump(target);
      draw(target);
      return;
    }
    spring.target = target;
    if (!frame) {
      last = performance.now();
      frame = requestAnimationFrame(tick);
    }
  };
}
