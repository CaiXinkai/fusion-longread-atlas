#!/usr/bin/env Rscript

# Step 03: distribution-based classification at gene-pair, breakpoint and
# isoform levels produced by Step 01.
#
# Usage:
# Rscript 03.classify_event_isoform_distribution.R [project_root] [output_dir] [step01_dir]

required <- c("data.table", "ggplot2", "scales", "svglite")
missing <- required[!vapply(required, requireNamespace, logical(1), quietly = TRUE)]
if (length(missing)) {
  stop("Missing R packages: ", paste(missing, collapse = ", "),
       "\nInstall with: install.packages(c(",
       paste(sprintf("'%s'", missing), collapse = ", "), "))")
}
suppressPackageStartupMessages({
  library(data.table)
  library(ggplot2)
  library(scales)
  library(svglite)
})

args <- commandArgs(trailingOnly = TRUE)
script_arg <- grep("^--file=", commandArgs(FALSE), value = TRUE)
script_path <- if (length(script_arg)) sub("^--file=", "", script_arg[1]) else NA_character_
script_root <- if (!is.na(script_path)) {
  normalizePath(file.path(dirname(script_path), "..", ".."), winslash = "/", mustWork = FALSE)
} else NA_character_

default_step01_name <- "01.recommended_ctat_ffpm0_plus_hc3"
has_project <- function(x) {
  !is.na(x) && nzchar(x) && file.exists(file.path(x, "data", "样本信息.xlsx"))
}

if (length(args) >= 1L) {
  root <- args[1]
  if (!has_project(root)) stop("Invalid project root: ", root)
} else if (nzchar(Sys.getenv("FUSION_PROJECT_ROOT")) &&
           has_project(Sys.getenv("FUSION_PROJECT_ROOT"))) {
  root <- Sys.getenv("FUSION_PROJECT_ROOT")
} else {
  candidates <- unique(c(
    script_root,
    getwd(),
    file.path(getwd(), "Fusion_longread"),
    dirname(getwd()),
    "E:/0_厦门大学/实验室项目/Fusion_longread"
  ))
  valid <- vapply(candidates, has_project, logical(1))
  if (!any(valid)) {
    stop("Cannot locate the Fusion_longread project root. Run with the project root as argument 1, ",
         "or set FUSION_PROJECT_ROOT.")
  }
  root <- candidates[which(valid)[1L]]
}
root <- normalizePath(root, winslash = "/", mustWork = TRUE)
out <- if (length(args) >= 2L) args[2] else file.path(
  root, "analysis", "result", "03.event_isoform_classification")
step01 <- if (length(args) >= 3L) args[3] else file.path(
  root, "analysis", "result", default_step01_name)
step01 <- normalizePath(step01, winslash = "/", mustWork = TRUE)
dir.create(out, recursive = TRUE, showWarnings = FALSE)

breakpoint_file <- file.path(step01, "01_high_confidence_breakpoint_sample_calls.tsv.gz")
if (!file.exists(breakpoint_file)) breakpoint_file <- file.path(step01, "01_high_confidence_event_sample_calls.tsv.gz")
files <- c(
  audit = file.path(step01, "01_sample_inclusion_audit.tsv"),
  gene_pair = file.path(step01, "01_high_confidence_gene_pair_sample_calls.tsv.gz"),
  breakpoint = breakpoint_file,
  isoform = file.path(step01, "01_high_confidence_isoform_sample_calls.tsv.gz")
)
for (f in files) if (!file.exists(f)) stop("Input not found: ", f)

# Only samples explicitly retained by data/样本信息.xlsx (via script 00) and available in
# Step 01 are eligible denominators. Data left on disk but absent from the tag
# files therefore cannot affect classification.
sample_meta <- fread(files[["audit"]], na.strings = c("", "NA"))
sample_meta[, sample_id := trimws(sample_id)]
sample_meta <- sample_meta[data_status == "available" &
                             toupper(as.character(included_in_step01)) == "TRUE",
                           .(sample_id, cohort, cancer, cell_line)]
sample_meta[, cohort := fifelse(tolower(cohort) == "cancer", "Cancer", "Normal")]
sample_meta[, `:=`(
  cancer = fifelse(is.na(cancer) | trimws(cancer) == "", NA_character_, trimws(cancer)),
  cell_line = fifelse(is.na(cell_line) | trimws(cell_line) == "", NA_character_, trimws(cell_line))
)]
sample_meta <- unique(sample_meta, by = "sample_id")

cancer_denominator <- sample_meta[cohort == "Cancer" & !is.na(cancer) & !is.na(cell_line),
                                  .(cell_line_total_samples = uniqueN(sample_id)),
                                  by = .(cancer, cell_line)]
total_cancer <- uniqueN(sample_meta[cohort == "Cancer", sample_id])
total_normal <- uniqueN(sample_meta[cohort == "Normal", sample_id])

primary_levels <- c("Normal background", "Cancer-Normal coexisting", "Cancer-specific candidate")
subtype_levels <- c(
  "Pan-cancer",
  "Single cancer, multiple cell lines",
  "Single cell line, recurrent",
  "Single positive sample, replication not assessable",
  "Single positive sample, assessable but not replicated",
  "Unique isoform, recurrent breakpoint",
  "Unique isoform, recurrent gene pair",
  "Single-sample unique gene pair, assessable but not replicated",
  "Metadata limited"
)

primary_labels <- c(
  "Normal background" = "Normal background",
  "Cancer-Normal coexisting" = "Cancer–Normal coexisting",
  "Cancer-specific candidate" = "Cancer-specific candidate"
)
subtype_labels <- c(
  "Pan-cancer" = "Pan-cancer (PC)",
  "Single cancer, multiple cell lines" = "Single cancer, multiple cell lines (SC-MCL)",
  "Single cell line, recurrent" = "Single cell line, recurrent (SCL-R)",
  "Single positive sample, replication not assessable" = "Single positive sample, replication not assessable (SPS-NA)",
  "Single positive sample, assessable but not replicated" = "Single positive sample, not replicated (SPS-NR)",
  "Unique isoform, recurrent breakpoint" = "Unique isoform, recurrent breakpoint (UI-RB)",
  "Unique isoform, recurrent gene pair" = "Unique isoform, recurrent gene pair (UI-RGP)",
  "Single-sample unique gene pair, assessable but not replicated" = "Single-sample unique gene pair, not replicated (SUGP-NR)",
  "Metadata limited" = "Metadata limited"
)

# Palette follows the supplied burden figure: blue marks Normal, red marks
# Cancer, and a muted purple explicitly represents overlap. Cancer-specific
# subtypes use a restrained red/orange sequence rather than unrelated hues.
primary_colours <- c(
  "Normal background" = "#3F5B93",
  "Cancer-Normal coexisting" = "#8A6F88",
  "Cancer-specific candidate" = "#E94B35"
)
subtype_colours <- c(
  "Pan-cancer" = "#A61E2D",
  "Single cancer, multiple cell lines" = "#C83E3A",
  "Single cell line, recurrent" = "#E65A45",
  "Single positive sample, replication not assessable" = "#F08A70",
  "Single positive sample, assessable but not replicated" = "#F4B2A3",
  "Unique isoform, recurrent breakpoint" = "#D96B5F",
  "Unique isoform, recurrent gene pair" = "#E88E7D",
  "Single-sample unique gene pair, assessable but not replicated" = "#F4B2A3",
  "Metadata limited" = "#A0A0A0"
)

read_feature_calls <- function(path, level) {
  selected <- c("sample_id", "feature_id", "fusion_name", "left_gene", "right_gene")
  if (level == "Isoform") selected <- c(selected, "breakpoint_id", "gene_pair_id")
  x <- fread(path, select = selected,
             na.strings = c("", "NA"), showProgress = TRUE)
  x[, sample_id := trimws(sample_id)]
  x <- x[sample_id %chin% sample_meta$sample_id]
  x <- unique(x, by = c("sample_id", "feature_id"))
  x[, feature_level := level]
  x
}

classify_level <- function(calls, level) {
  present <- merge(calls, sample_meta, by = "sample_id", all.x = TRUE)
  annotation_cols <- c("feature_id", "fusion_name", "left_gene", "right_gene")
  if (level == "Isoform") annotation_cols <- c(annotation_cols, "breakpoint_id", "gene_pair_id")
  annotation <- unique(present[, ..annotation_cols], by = "feature_id")

  cl <- present[cohort == "Cancer" & !is.na(cancer) & !is.na(cell_line),
                .(positive_samples = uniqueN(sample_id)),
                by = .(feature_id, cancer, cell_line)]
  cl <- merge(cl, cancer_denominator, by = c("cancer", "cell_line"), all.x = TRUE)

  cl_summary <- cl[, .(
    cancer_cell_line_count = uniqueN(paste(cancer, cell_line, sep = "::")),
    replicated_cell_line_count = uniqueN(paste(cancer[positive_samples >= 2],
                                               cell_line[positive_samples >= 2], sep = "::")),
    max_positive_samples_same_cell_line = max(positive_samples),
    sole_positive_cell_line_total_samples = if (.N == 1L) cell_line_total_samples[1L] else NA_integer_,
    supporting_cell_lines = paste(sort(unique(cell_line)), collapse = ",")
  ), by = feature_id]

  z <- present[, .(
    cancer_sample_count = uniqueN(sample_id[cohort == "Cancer"]),
    normal_sample_count = uniqueN(sample_id[cohort == "Normal"]),
    cancer_type_count = uniqueN(cancer[cohort == "Cancer" & !is.na(cancer)]),
    cancer_types = paste(sort(unique(cancer[cohort == "Cancer" & !is.na(cancer)])), collapse = ",")
  ), by = feature_id]
  z <- merge(z, cl_summary, by = "feature_id", all.x = TRUE)
  z <- merge(z, annotation, by = "feature_id", all.x = TRUE)
  if (level == "Isoform") {
    bp_support <- present[cohort == "Cancer",
                          .(parent_breakpoint_cancer_sample_count = uniqueN(sample_id)),
                          by = breakpoint_id]
    gp_support <- present[cohort == "Cancer",
                          .(parent_gene_pair_cancer_sample_count = uniqueN(sample_id)),
                          by = gene_pair_id]
    z <- merge(z, bp_support, by = "breakpoint_id", all.x = TRUE)
    z <- merge(z, gp_support, by = "gene_pair_id", all.x = TRUE)
  }
  for (nm in c("cancer_cell_line_count", "replicated_cell_line_count",
               "max_positive_samples_same_cell_line")) {
    z[is.na(get(nm)), (nm) := 0L]
  }
  z[, `:=`(
    feature_level = level,
    cancer_denominator = total_cancer,
    normal_denominator = total_normal,
    cancer_prevalence = cancer_sample_count / total_cancer,
    normal_prevalence = normal_sample_count / total_normal
  )]

  z[, primary_class := fifelse(
    cancer_sample_count > 0 & normal_sample_count == 0, "Cancer-specific candidate",
    fifelse(cancer_sample_count > 0 & normal_sample_count > 0, "Cancer-Normal coexisting",
            fifelse(cancer_sample_count == 0 & normal_sample_count > 0,
                    "Normal background", "Unclassified")))]

  z[, cancer_specific_subtype := NA_character_]
  z[primary_class == "Cancer-specific candidate" & cancer_type_count >= 2,
    cancer_specific_subtype := "Pan-cancer"]
  z[primary_class == "Cancer-specific candidate" & cancer_type_count == 1 &
      cancer_cell_line_count >= 2,
    cancer_specific_subtype := "Single cancer, multiple cell lines"]
  z[primary_class == "Cancer-specific candidate" & cancer_type_count == 1 &
      cancer_cell_line_count == 1 & max_positive_samples_same_cell_line >= 2,
    cancer_specific_subtype := "Single cell line, recurrent"]
  z[primary_class == "Cancer-specific candidate" & cancer_sample_count == 1 &
      cancer_cell_line_count == 1 & sole_positive_cell_line_total_samples == 1,
    cancer_specific_subtype := "Single positive sample, replication not assessable"]
  z[primary_class == "Cancer-specific candidate" & cancer_sample_count == 1 &
      cancer_cell_line_count == 1 & sole_positive_cell_line_total_samples > 1,
    cancer_specific_subtype := "Single positive sample, assessable but not replicated"]
  if (level == "Isoform") {
    z[cancer_specific_subtype == "Single positive sample, assessable but not replicated" &
        parent_breakpoint_cancer_sample_count >= 2,
      cancer_specific_subtype := "Unique isoform, recurrent breakpoint"]
    z[cancer_specific_subtype == "Single positive sample, assessable but not replicated" &
        parent_gene_pair_cancer_sample_count >= 2,
      cancer_specific_subtype := "Unique isoform, recurrent gene pair"]
    z[cancer_specific_subtype == "Single positive sample, assessable but not replicated",
      cancer_specific_subtype := "Single-sample unique gene pair, assessable but not replicated"]
  }
  z[primary_class == "Cancer-specific candidate" & is.na(cancer_specific_subtype),
    cancer_specific_subtype := "Metadata limited"]
  z
}

gene_pair_calls <- read_feature_calls(files[["gene_pair"]], "Gene pair")
breakpoint_calls <- read_feature_calls(files[["breakpoint"]], "Breakpoint")
isoform_calls <- read_feature_calls(files[["isoform"]], "Isoform")
gene_pair_atlas <- classify_level(gene_pair_calls, "Gene pair")
breakpoint_atlas <- classify_level(breakpoint_calls, "Breakpoint")
isoform_atlas <- classify_level(isoform_calls, "Isoform")
all_atlas <- rbindlist(list(gene_pair_atlas, breakpoint_atlas, isoform_atlas), fill = TRUE)
feature_level_order <- c("Gene pair", "Breakpoint", "Isoform")

fwrite(gene_pair_atlas, file.path(out, "03_gene_pair_classification_atlas.tsv"), sep = "\t", na = "NA")
fwrite(breakpoint_atlas, file.path(out, "03_breakpoint_classification_atlas.tsv"), sep = "\t", na = "NA")
# Compatibility alias for downstream code written before Event was renamed Breakpoint.
fwrite(breakpoint_atlas, file.path(out, "03_event_classification_atlas.tsv"), sep = "\t", na = "NA")
fwrite(isoform_atlas, file.path(out, "03_isoform_classification_atlas.tsv"), sep = "\t", na = "NA")

primary_counts <- all_atlas[primary_class %chin% primary_levels,
                            .(N = .N), by = .(feature_level, primary_class)]
primary_counts[, proportion := N / sum(N), by = feature_level]
primary_counts[, order_id := match(primary_class, primary_levels)]
primary_counts[, feature_order := match(feature_level, feature_level_order)]
setorder(primary_counts, feature_order, order_id)
primary_counts[, c("feature_order", "order_id") := NULL]
fwrite(primary_counts, file.path(out, "03_primary_class_counts.tsv"), sep = "\t")

subtype_counts <- all_atlas[primary_class == "Cancer-specific candidate",
                            .(N = .N), by = .(feature_level, cancer_specific_subtype)]

# UI-RB/UI-RGP/SUGP-NR describe the relationship between an exact isoform and
# its parent breakpoint/gene pair, so they are valid only at Isoform level.
# Conversely, the generic SPS-NR label is retained only for Gene pair and
# Breakpoint; exact single-sample isoforms are resolved into the three
# hierarchy-aware subtypes above.
isoform_only_subtypes <- c(
  "Unique isoform, recurrent breakpoint",
  "Unique isoform, recurrent gene pair",
  "Single-sample unique gene pair, assessable but not replicated"
)
if (any(subtype_counts[feature_level != "Isoform",
                       cancer_specific_subtype %chin% isoform_only_subtypes])) {
  stop("Internal classification error: isoform-only subtype found outside Isoform level")
}
if (any(subtype_counts[feature_level == "Isoform",
                       cancer_specific_subtype == "Single positive sample, assessable but not replicated"])) {
  stop("Internal classification error: unresolved SPS-NR found at Isoform level")
}
subtype_counts[, proportion := N / sum(N), by = feature_level]
subtype_counts[, order_id := match(cancer_specific_subtype, subtype_levels)]
subtype_counts[, feature_order := match(feature_level, feature_level_order)]
setorder(subtype_counts, feature_order, order_id)
subtype_counts[, c("feature_order", "order_id") := NULL]
fwrite(subtype_counts, file.path(out, "03_cancer_specific_subtype_counts.tsv"), sep = "\t")

audit <- data.table(
  metric = c("eligible_cancer_samples", "eligible_normal_samples",
             "high_confidence_gene_pairs", "high_confidence_breakpoints", "high_confidence_isoforms",
             "step01_input_directory", "primary_definition", "gene_pair_definition",
             "breakpoint_definition", "isoform_definition"),
  value = c(total_cancer, total_normal, nrow(gene_pair_atlas), nrow(breakpoint_atlas), nrow(isoform_atlas),
            step01,
            "Cancer detected and absent from every eligible Normal sample",
            "Directional left-gene/right-gene pair, independent of breakpoints",
            "Step-01 primary 5-bp-standardised fusion breakpoint",
            "Breakpoint plus splice type and orientation-normalised internal junction chain; strict terminal prefix/suffix chains collapse when all overlapping coordinates are within 5 bp")
)
fwrite(audit, file.path(out, "03_analysis_audit.tsv"), sep = "\t")

theme_nature <- function(base_size = 9) {
  theme_classic(base_size = base_size, base_family = "Arial") +
    theme(
      axis.text = element_text(colour = "black", size = base_size - 1),
      axis.title = element_text(colour = "black", size = base_size),
      axis.line = element_line(colour = "black", linewidth = 0.45),
      axis.ticks = element_line(colour = "black", linewidth = 0.4),
      strip.background = element_blank(),
      strip.text = element_text(face = "bold", size = base_size),
      legend.position = "none",
      plot.title = element_blank(),
      plot.subtitle = element_blank(),
      plot.caption = element_blank(),
      panel.spacing = grid::unit(0.65, "lines"),
      plot.margin = margin(5, 12, 5, 5)
    )
}

save_plot <- function(plot, stem, width, height) {
  pdf_device <- if (capabilities("cairo")) grDevices::cairo_pdf else grDevices::pdf
  ggsave(file.path(out, paste0(stem, ".pdf")), plot, width = width, height = height,
         units = "in", device = pdf_device, bg = "white")
  ggsave(file.path(out, paste0(stem, ".svg")), plot, width = width, height = height,
         units = "in", device = svglite::svglite, bg = "white")
  ggsave(file.path(out, paste0(stem, ".png")), plot, width = width, height = height,
         units = "in", dpi = 600, bg = "white")
}

primary_plot_data <- copy(primary_counts)
primary_plot_data[, feature_level := factor(feature_level, levels = feature_level_order)]
primary_plot_data[, display := factor(primary_labels[primary_class],
                                      levels = rev(unname(primary_labels[primary_levels])))]
primary_plot_data[, label := paste0(comma(N), "  (", percent(proportion, accuracy = 0.1), ")")]
p_primary <- ggplot(primary_plot_data, aes(N, display, fill = primary_class)) +
  geom_col(width = 0.66) +
  geom_text(aes(label = label), hjust = -0.06, size = 2.7, family = "Arial") +
  facet_grid(feature_level ~ ., scales = "free_x") +
  scale_fill_manual(values = primary_colours, drop = FALSE) +
  scale_x_continuous(labels = label_number(scale_cut = cut_short_scale()),
                     expand = expansion(mult = c(0, 0.23))) +
  labs(x = "Number of high-confidence features", y = NULL) +
  theme_nature()
save_plot(p_primary, "03A_primary_gene_pair_breakpoint_isoform_classification", 7.2, 6.2)

subtype_plot_data <- copy(subtype_counts)
subtype_plot_data[, feature_level := factor(feature_level, levels = feature_level_order)]
subtype_plot_data[, display := factor(subtype_labels[cancer_specific_subtype],
                                      levels = rev(unname(subtype_labels[subtype_levels])))]
subtype_plot_data[, label := paste0(comma(N), "  (", percent(proportion, accuracy = 0.1), ")")]
p_subtype <- ggplot(subtype_plot_data, aes(N, display, fill = cancer_specific_subtype)) +
  geom_col(width = 0.66) +
  geom_text(aes(label = label), hjust = -0.04, size = 2.55, family = "Arial") +
  # Each feature level has a different valid subtype vocabulary. Free y scales
  # prevent isoform-only labels from appearing in Gene pair/Breakpoint panels
  # and prevent the generic SPS-NR label from appearing in the Isoform panel.
  facet_grid(feature_level ~ ., scales = "free", space = "free_y") +
  scale_fill_manual(values = subtype_colours, drop = FALSE) +
  scale_x_continuous(labels = label_number(scale_cut = cut_short_scale()),
                     expand = expansion(mult = c(0, 0.30))) +
  labs(x = "Number of Cancer-specific candidates", y = NULL) +
  theme_nature()
save_plot(p_subtype, "03B_cancer_specific_gene_pair_breakpoint_isoform_subtypes", 7.2, 8.0)

message("Step 03 completed: ", out)
