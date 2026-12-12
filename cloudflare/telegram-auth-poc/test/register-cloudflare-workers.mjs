import { registerHooks } from 'node:module';

const durableObjectShim = 'data:text/javascript,export class DurableObject { constructor(ctx, env) { this.ctx = ctx; this.env = env; } }';

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === 'cloudflare:workers') {
      return { url: durableObjectShim, shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },
});
