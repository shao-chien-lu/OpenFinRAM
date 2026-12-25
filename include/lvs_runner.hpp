#pragma once

#include <string>

namespace OpenFinRAM {

/**
 * @brief Run LVS using calibre and check result.
 * @param project_root Project root directory (e.g. ".")
 * @param layout_path Layout GDS path (relative to project root)
 * @param netlist_path Netlist path (relative to project root)
 * @param cell_name Top cell name for LVS
 * @param log_path Output log file path (optional)
 * @param error Error message if any (optional)
 * @return true if LVS completed and is CORRECT
 */
bool run_lvs(const std::string& project_root,
             const std::string& layout_path,
             const std::string& netlist_path,
             const std::string& cell_name,
             std::string* log_path,
             std::string* error);

enum class OpenLvsResult { Match, Mismatch, NotRun };

/**
 * @brief Transistor-level LVS with KLayout, through scripts/open_lvs.py.
 *
 * The routed controller and the standard cells are compared as circuits, and
 * the array cells within the macro.
 *
 * @param cdl_path Netlist of the standard cells
 * @param out_dir Directory for the verdict, lvs.json, and KLayout's files
 * @param report The verdict in words, or why there is none
 */
OpenLvsResult run_open_lvs(const std::string& layout_path,
                           const std::string& netlist_path,
                           const std::string& cdl_path,
                           const std::string& cell_name,
                           const std::string& out_dir,
                           std::string* report);

} // namespace OpenFinRAM
