export const sectionSlug = (name: string) => name.toLowerCase().replace(/\s+/g, "-");

// A link that opens a Settings section; Settings opens it, then drops `section` so the next click acts again.
export const settingsSectionLink = (category: string, name: string) =>
  `/settings?category=${category.toLowerCase()}&section=${sectionSlug(name)}`;
