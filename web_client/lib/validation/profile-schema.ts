import { z } from "zod";

/**
 * Profile Update Schema
 * Validates user profile updates with strict type checking
 */
export const profileUpdateSchema = z.object({
    displayName: z
        .string()
        .trim()
        .min(2, "Il nome deve contenere almeno 2 caratteri")
        .max(50, "Il nome non può superare i 50 caratteri")
        .regex(/^[\p{L}\p{M}\s'.’\-]+$/u, "Il nome può contenere solo lettere, spazi, apostrofi e trattini")
        .optional(),

    photoURL: z
        .string()
        .url("URL foto non valido")
        .optional(),
});

/**
 * User Preferences Schema
 * Validates notification and UI preferences
 */
export const userPreferencesSchema = z.object({
    notifications: z.object({
        email: z.boolean().default(true),
        quoteReady: z.boolean().default(true),
    }).default({
        email: true,
        quoteReady: true,
    }),

    ui: z.object({
        // The backend sends null when no theme was chosen.
        theme: z.enum(["light", "dark"]).nullish(),
        sidebarCollapsed: z.boolean().default(false),
    }).optional(),
});

// Type exports for TypeScript
export type ProfileUpdateData = z.infer<typeof profileUpdateSchema>;
export type UserPreferences = z.infer<typeof userPreferencesSchema>;
