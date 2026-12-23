import { z } from 'zod';
import { projectDetailsSchema, savedProjectDetailsSchema, addressSchema } from '../lib/validation/project-details-schema';
import { projectSchema } from '../lib/validation/project-schema';

export const projectStatusSchema = z.enum(['draft', 'analyzing', 'quoted', 'rendering', 'completed']);
export type ProjectStatus = z.infer<typeof projectStatusSchema>;

export const propertyTypeSchema = z.enum(['apartment', 'villa', 'commercial']);
export type PropertyType = z.infer<typeof propertyTypeSchema>;

export type Address = z.infer<typeof addressSchema>;

export type ProjectDetails = z.infer<typeof savedProjectDetailsSchema>;

/** Body of PATCH /api/projects/{id}/details. */
export type ProjectDetailsUpdate = z.infer<typeof projectDetailsSchema>;

export type Project = z.infer<typeof projectSchema>;

/** Body of POST /api/projects/{id}/files — Golden Sync with ProjectFileMetadata (models/project.py). */
export interface ProjectFileMetadata {
    /** 1-300 characters, no "/"; not ".", ".." or "__…__" (it names a document). */
    file_id: string;
    /** At most 2048 characters. */
    url: string;
    /** At most 255 characters. */
    name: string;
    /** At most 100 characters. */
    type: string;
    /** Bytes, zero or more. */
    size: number;
    /** Object path in the bucket: must be under projects/{id}/uploads/ */
    storage_path?: string | null;
    /** Room the file belongs to (see types/room.ts) */
    room_id?: string | null;
}
