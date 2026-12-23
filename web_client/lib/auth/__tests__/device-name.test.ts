import { deviceName } from '../device-name';

const SAFARI = 'AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0';
const CHROME = 'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0';

describe('deviceName', () => {
    it.each([
        ['iPhone', `Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) ${SAFARI} Mobile/15E148 Safari/604.1`, 5],
        ['iPad', `Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) ${SAFARI} Safari/605.1.15`, 5],
        ['Mac · Safari', `Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) ${SAFARI} Safari/605.1.15`, 0],
        ['Android · Chrome', `Mozilla/5.0 (Linux; Android 10; K) ${CHROME} Mobile Safari/537.36`, 5],
        ['Windows · Chrome', `Mozilla/5.0 (Windows NT 10.0; Win64; x64) ${CHROME} Safari/537.36`, 0],
        ['Windows · Edge', `Mozilla/5.0 (Windows NT 10.0; Win64; x64) ${CHROME} Safari/537.36 Edg/143.0.0.0`, 0],
        ['Windows · Firefox', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:146.0) Gecko/20100101 Firefox/146.0', 0],
        ['Windows', 'Mozilla/5.0 (Windows NT 10.0)', 0],
    ])('%s', (name, userAgent, maxTouchPoints) => {
        expect(deviceName({ userAgent, maxTouchPoints })).toBe(name);
    });

    it('gives no name to an unknown device', () => {
        expect(deviceName({ userAgent: 'jsdom', maxTouchPoints: 0 })).toBeNull();
    });
});
