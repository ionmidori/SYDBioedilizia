describe('instrumentation-client', () => {
    test('Zod never probes eval, which the CSP blocks', async () => {
        const probes: unknown[][] = [];
        const RealFunction = globalThis.Function;
        globalThis.Function = new Proxy(RealFunction, {
            apply(target, thisArg, args: unknown[]) {
                probes.push(args);
                return Reflect.apply(target, thisArg, args);
            },
            construct(target, args: unknown[]) {
                probes.push(args);
                return Reflect.construct(target, args);
            },
        });
        try {
            await import('../instrumentation-client');
            const { z } = await import('zod');
            expect(z.config().jitless).toBe(true);
            z.object({ name: z.string() }).parse({ name: 'Bagno' });
        } finally {
            globalThis.Function = RealFunction;
        }
        expect(probes).toEqual([]);
    });
});
