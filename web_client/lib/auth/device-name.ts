/** First match wins: Edge, Opera and Samsung Internet also say "Chrome", and Chrome says "Safari". */
const BROWSERS: ReadonlyArray<[RegExp, string]> = [
    [/Edg(e|A|iOS)?\//, 'Edge'],
    [/OPR\//, 'Opera'],
    [/SamsungBrowser\//, 'Samsung Internet'],
    [/Firefox\//, 'Firefox'],
    [/Chrome\//, 'Chrome'],
    [/Safari\//, 'Safari'],
];

function systemOf(userAgent: string, maxTouchPoints: number): string | null {
    if (/iPhone/.test(userAgent)) return 'iPhone';
    // Safari on iPad says "Macintosh": no Mac has a touch screen.
    if (/iPad/.test(userAgent) || (/Macintosh/.test(userAgent) && maxTouchPoints > 1)) return 'iPad';
    if (/Android/.test(userAgent)) return 'Android';
    if (/Windows/.test(userAgent)) return 'Windows';
    if (/Macintosh/.test(userAgent)) return 'Mac';
    if (/CrOS/.test(userAgent)) return 'Chromebook';
    if (/Linux/.test(userAgent)) return 'Linux';
    return null;
}

/**
 * A simple name for this device, to tell one passkey from another in the profile
 * ("iPhone", "Windows · Chrome"); `null` when unknown. The backend accepts letters,
 * digits, spaces and `· . -`, up to 40 characters.
 */
export function deviceName({ userAgent, maxTouchPoints }: Pick<Navigator, 'userAgent' | 'maxTouchPoints'>): string | null {
    const system = systemOf(userAgent, maxTouchPoints);
    // On iPhone and iPad the passkey belongs to the device, whatever the browser.
    if (system === null || system === 'iPhone' || system === 'iPad') return system;
    const browser = BROWSERS.find(([pattern]) => pattern.test(userAgent))?.[1];
    return browser ? `${system} · ${browser}` : system;
}
