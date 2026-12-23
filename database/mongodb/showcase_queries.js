// Queries to show in class. Open MongoDB Compass, connect to
// mongodb://127.0.0.1:27018, open its shell and run:  use food_rescue

// 1. Geospatial: available food within 8 km, nearest first
db.food_items.aggregate([
  { $geoNear: {
      near: { type: "Point", coordinates: [74.3587, 31.5204] },
      distanceField: "metres", maxDistance: 8000, key: "location",
      query: { status: "available" } } },
  { $project: { title: 1, dietary_tags: 1, metres: { $round: ["$metres", 0] } } }
]);

// 2. Full-text search with a relevance score
db.food_items.find(
  { $text: { $search: "vegetable rice" }, status: "available" },
  { title: 1, score: { $meta: "textScore" } }
).sort({ score: { $meta: "textScore" } });

// 3. Flexible metadata: only some documents have this field
db.food_items.find({ "metadata.storage": "refrigerated" }, { title: 1, metadata: 1 });

// 4. Several summaries in one pass
db.food_items.aggregate([
  { $facet: {
      by_category: [{ $sortByCount: "$category.code" }],
      by_diet: [{ $unwind: "$dietary_tags" }, { $sortByCount: "$dietary_tags" }] } }
]);

// 5. How often donors kept the category suggested by the AI
db.ai_predictions.aggregate([
  { $group: { _id: null, total: { $sum: 1 },
      kept: { $sum: { $cond: [{ $eq: ["$predicted_category", "$confirmed_category"] }, 1, 0] } } } }
]);

// 6. Schema validation: this insert must be rejected
db.food_items.insertOne({ title: "No location", status: "available" });
