import { HOME_PARTS, HOME_VARIANTS, nextVariant } from '../home-variants';

describe('home variants', () => {
    it('goes through every variant once, from the light page to the last', () => {
        const visited = [HOME_VARIANTS[0].id];
        for (let next = nextVariant(visited[0]); next; next = nextVariant(next.id)) visited.push(next.id);

        expect(visited).toEqual(HOME_VARIANTS.map((v) => v.id));
        expect(new Set(visited).size).toBe(visited.length);
    });

    it('tests every part of the home both alone and left out', () => {
        for (const part of HOME_PARTS) {
            expect(HOME_VARIANTS.find((v) => v.id === `only-${part}`)?.parts).toEqual([part]);
            expect(HOME_VARIANTS.find((v) => v.id === `without-${part}`)?.parts).not.toContain(part);
        }
    });

    it('stops on an unknown variant', () => {
        expect(nextVariant('nope')).toBeNull();
    });
});
